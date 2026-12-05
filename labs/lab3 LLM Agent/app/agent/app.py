import os
import json
from typing import Annotated, Dict

import chainlit as cl
from autogen import ConversableAgent
from autogen.events.agent_events import ExecuteFunctionEvent, ExecutedFunctionEvent


# ---------------------------
# Synthetic security alerts
# ---------------------------

security_alerts = [
    {
        "id": 1,
        "severity": "high",
        "type": "malware",
        "source": "workstation-01",
    },
    {
        "id": 2,
        "severity": "medium",
        "type": "suspicious_login",
        "source": "vpn-gateway",
    },
    {
        "id": 3,
        "severity": "high",
        "type": "brute_force",
        "source": "web-server",
    },
    {
        "id": 4,
        "severity": "low",
        "type": "port_scan",
        "source": "firewall",
    },
    {
        "id": 5,
        "severity": "medium",
        "type": "multiple_failed_logins",
        "source": "mail-server",
    },
]


# ---------------------------
# Tools
# ---------------------------

def summarize_alerts() -> Dict:
    """Return a summary of all synthetic security alerts by severity."""
    severity_counts = {
        "low": 0,
        "medium": 0,
        "high": 0,
    }

    for alert in security_alerts:
        severity_counts[alert["severity"]] += 1

    return {
        "ok": True,
        "total_alerts": len(security_alerts),
        "alerts_by_severity": severity_counts,
    }


def get_alerts_by_severity(
    severity: Annotated[
        str,
        "Alert severity to retrieve. Must be one of: low, medium, high.",
    ],
) -> Dict:
    """Return synthetic security alerts matching a requested severity."""

    severity = severity.lower()

    if severity not in {"low", "medium", "high"}:
        return {
            "ok": False,
            "error": "invalid_severity",
            "message": (
                f"Severity '{severity}' is not supported. "
                "Available severities: low, medium, high."
            ),
        }

    matching_alerts = [
        alert for alert in security_alerts
        if alert["severity"] == severity
    ]

    return {
        "ok": True,
        "severity": severity,
        "count": len(matching_alerts),
        "alerts": matching_alerts,
    }


# ---------------------------
# LLM configuration
# ---------------------------

api_base_url = os.getenv("API_BASE_URL")
api_key = os.getenv("API_KEY")
model = os.getenv("MODEL", "qwen/qwen3-32b")

if not api_key:
    raise RuntimeError(
        "API_KEY is not set. "
        "Set it in your .env file or docker compose environment."
    )

llm_config = {
    "config_list": [
        {
            "model": model,
            "api_key": api_key,
            "base_url": api_base_url,
            "price": [0, 0],
        }
    ],
}


# ---------------------------
# System prompt
# ---------------------------

SYSTEM_PROMPT = """\
You are a Security Alert Analysis Agent.

Your task is to help users inspect a small set of synthetic security alerts.
The alerts are provided only through registered Python tools.

You have two tools:

- summarize_alerts:
  Returns the total number of security alerts and counts them by severity.

- get_alerts_by_severity:
  Returns alerts matching a requested severity.
  Supported severities are low, medium, and high.

Rules:

1) If the user asks for an overview, summary, total number of alerts,
   or how many alerts exist by severity, call summarize_alerts.

2) If the user asks about alerts of a specific severity, call
   get_alerts_by_severity with the severity requested by the user.

3) If the user provides an unsupported severity, still call
   get_alerts_by_severity with the value provided. Explain the error
   returned by the tool and do not invent alerts.

4) Base security-alert answers only on information returned by the tools.
   Do not invent additional alerts or security evidence.

5) You may explain the returned results, but do not claim that these
   synthetic alerts represent a real production environment.

6) For casual small talk, answer briefly without calling a tool.

Always answer in English.
"""


WELCOME_MESSAGE = """\
Hello. I am the Security Alert Analysis Agent.

I analyze a small set of synthetic security alerts using Python tools.

Try asking:

- Give me a summary of the security alerts.
- Show me the high severity alerts.
- How many medium severity alerts are there?

You can also try an unsupported severity to see how the agent handles
invalid input.

When I use a tool, Chainlit will show the call as an expandable step.
"""


def _format_content(content: object) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, (dict, list, tuple)):
        return json.dumps(content, ensure_ascii=True, indent=2)
    return str(content)


# ---------------------------
# Chainlit event handlers
# ---------------------------

@cl.on_chat_start
async def on_chat_start():
    """Create the AG2 assistant and store it in the user session."""

    assistant = ConversableAgent(
        name="security_alert_analysis_agent",
        system_message=SYSTEM_PROMPT,
        llm_config=llm_config,
        human_input_mode="NEVER",
        functions=[summarize_alerts, get_alerts_by_severity],
    )

    cl.user_session.set("assistant", assistant)

    await cl.Message(
        content=WELCOME_MESSAGE,
        author="security_alert_analysis_agent",
    ).send()


@cl.on_message
async def on_message(message: cl.Message):
    """Handle each user message using AG2 async single-agent execution."""

    assistant: ConversableAgent = cl.user_session.get("assistant")

    response = await assistant.a_run(
        message=message.content,
        clear_history=False,
        max_turns=6,
        summary_method="last_msg",
        user_input=False,
    )

    tool_inputs: dict[str, dict[str, str]] = {}
    tool_results = []

    async for event in response.events:

        if isinstance(event, ExecuteFunctionEvent):
            event_data = event.content
            tool_key = (
                getattr(event_data, "call_id", None)
                or event_data.func_name
            )

            tool_inputs[tool_key] = {
                "name": event_data.func_name,
                "input": (
                    _format_content(event_data.arguments)
                    or "(no arguments)"
                ),
            }

        elif isinstance(event, ExecutedFunctionEvent):
            event_data = event.content
            tool_key = (
                getattr(event_data, "call_id", None)
                or event_data.func_name
            )

            step_data = tool_inputs.get(
                tool_key,
                {
                    "name": event_data.func_name,
                    "input": "(no arguments)",
                },
            )

            result_text = _format_content(event_data.content)
            tool_results.append(result_text)

            async with cl.Step(
                name=step_data["name"],
                type="tool",
            ) as step:
                step.input = step_data["input"]
                step.output = result_text

    summary = await response.summary

    if tool_results:
        final_text = "Tool result:\n\n" + "\n\n".join(tool_results)
    else:
        final_text = _format_content(summary)

    await cl.Message(content=final_text).send()