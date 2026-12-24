"""The brain: asks Gemini what to do next. The only file that knows which model is used.

It is given the conversation so far and the tools the agent may use. It answers with the model's
thought summaries, its text and the tool calls it asks for. It never runs a tool.
Every request carries the whole conversation and is sent with store=False, so Google does not keep it
as a stored interaction.
"""
import asyncio
import os
from dataclasses import dataclass, field

DEFAULT_MODEL = "gemini-4-hydrogen"
TIMEOUT = 180  # seconds to wait for one answer


class BrainError(Exception):
    """The model could not answer."""


@dataclass
class Call:
    """One tool call the model asks for."""
    id: str
    name: str
    arguments: dict


@dataclass
class Reply:
    """One answer from the model."""
    steps: list                                   # what the model sent, kept unchanged for the next request
    thoughts: list = field(default_factory=list)  # thought summaries, in order
    text: str = ""
    calls: list = field(default_factory=list)


def has_key():
    return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))


def model_name():
    return os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)


# --- the three shapes the model reads ---------------------------------------
def user_step(text):
    return {"type": "user_input", "content": [{"type": "text", "text": text}]}


def result_step(call, text, failed=False):
    step = {"type": "function_result", "name": call.name, "call_id": call.id, "result": text}
    if failed:
        step["is_error"] = True
    return step


def tool_spec(name, description, schema):
    return {"type": "function", "name": name, "description": description, "parameters": simple_schema(schema)}


def simple_schema(schema):
    """Make an MCP tool schema plain. MCP writes an optional value as 'this type or null' with a
    default of null. The model only needs the type: a value it leaves out stays optional."""
    if not isinstance(schema, dict):
        return schema
    options = schema.get("anyOf") or []
    real = [option for option in options if option != {"type": "null"}]
    if len(real) == 1 and len(options) == 2:
        schema = {**{key: value for key, value in schema.items() if key != "anyOf"}, **real[0]}
    plain = {}
    for key, value in schema.items():
        if key in ("default", "title"):
            continue
        if key == "properties":  # the keys here are parameter names, so keep every one
            plain[key] = {name: simple_schema(part) for name, part in value.items()}
        elif key == "items":
            plain[key] = simple_schema(value)
        elif key == "anyOf":
            plain[key] = [simple_schema(option) for option in value]
        else:
            plain[key] = value
    if plain.get("properties") == {}:  # a tool with no parameters: just say it takes an object
        del plain["properties"]
    return plain


def read_reply(steps):
    """Sort the model's steps into thought summaries, text and tool calls."""
    reply = Reply(steps=[step.model_dump() for step in steps])
    for step in steps:
        if step.type == "thought":
            reply.thoughts += [part.text for part in step.summary or [] if part.type == "text" and part.text]
        elif step.type == "function_call":
            reply.calls.append(Call(step.id, step.name, dict(step.arguments or {})))
        elif step.type == "model_output":
            reply.text += "".join(part.text for part in step.content or [] if part.type == "text")
    return reply


class GeminiBrain:
    """Talks to the Gemini API. The API key is read from GEMINI_API_KEY and stays in this process."""

    def __init__(self):
        if not has_key():
            raise BrainError("No API key. Put GEMINI_API_KEY in the .env file and start the server again.")
        from google import genai  # imported here, so the MCP server and the tests run without it
        self.client = genai.Client()

    async def reply(self, history, tools, instructions):
        request = {"model": model_name(), "input": history, "system_instruction": instructions, "store": False,
                   "generation_config": {"thinking_summaries": "auto"}}
        if os.environ.get("GEMINI_THINKING"):  # low, medium, high or xhigh. Empty means the model's default.
            request["generation_config"]["thinking_level"] = os.environ["GEMINI_THINKING"]
        if tools:
            request["tools"] = tools
        try:
            interaction = await asyncio.wait_for(self.client.aio.interactions.create(**request), TIMEOUT)
        except asyncio.TimeoutError:
            raise BrainError(f"Gemini did not answer within {TIMEOUT} seconds.") from None
        except Exception as problem:  # the SDK has its own error classes, and they all end here
            raise BrainError(f"Gemini did not answer. {type(problem).__name__}: {problem}") from problem
        reply = read_reply(interaction.steps or [])
        if not reply.text and not reply.calls:  # for example, it ran out of output while thinking
            raise BrainError(f"Gemini sent no answer (status: {interaction.status}).")
        return reply
