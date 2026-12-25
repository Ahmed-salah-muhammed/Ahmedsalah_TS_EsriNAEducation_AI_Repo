"""The brain: asks a model what to do next. The only file that knows which model is used.

It is given the conversation so far and the tools the agent may use. It answers with the model's
thoughts, its text and the tool calls it asks for, and passes the words on while the model writes them.
It never runs a tool.

Two makers can be asked. With DEEPSEEK_API_KEY in the .env file the app asks DeepSeek, otherwise Google's
Gemini. Every request carries the whole conversation. To Gemini it is sent with store=False, so Google
does not keep it as a stored interaction.

When a model is busy, the wait is short and it is said. One request is one try: a model that is
overloaded, over its limit or silent for too long counts as busy, the page is told, and another try
follows, with the second model when one is named. Google's SDK, left to itself, would try five times
without a word, which can take minutes.
"""
import asyncio
import json
import os
import time
from dataclasses import dataclass, field

# For each maker: the model that is asked, and the one to turn to when the first is busy or refused.
MODELS = {
    "gemini": ("gemini-3.5-flash-lite", "gemini-4-hydrogen"),  # the fastest in Google's list of December 2026
    "deepseek": ("deepseek-flash", ""),
}
DEEPSEEK = "https://api.deepseek.com/chat/completions"  # DeepSeek's own address
DEFAULT_THINKING = "low"  # left to itself a model can think for minutes before its first step
FIRST_WAIT = 25      # seconds to wait for an answer to begin. After that the model counts as busy
TIMEOUT = 120        # seconds to wait for one whole answer
PAUSES = (0, 1, 3)   # seconds to wait before each try: three tries, and then the page is told
PATIENCE = 60        # seconds after which no further try is started
REST = 60            # seconds a busy model is left alone when another model can be asked


class BrainError(Exception):
    """The model could not answer."""


class Busy(Exception):
    """The model did not answer now and may answer on another try: it is overloaded, a limit was
    reached, the connection broke, or nothing came back in time.
    The message is a few words for the page. detail: the maker's own words, for the log.
    wait: the seconds the server asked for before the next try."""

    def __init__(self, why, detail="", wait=0):
        super().__init__(why)
        self.detail, self.wait = detail, wait


class Unusable(Busy):
    """The model refused the request, and the same request would be refused again.
    lasting: the refusal is about the key or the model, not about this one request, so the model is
    not asked again in this run."""

    def __init__(self, why, detail="", lasting=False):
        super().__init__(why, detail)
        self.lasting = lasting


class Refused(Exception):
    """An answer with an error status, from a maker that is asked without an SDK."""

    def __init__(self, status_code, said, headers=None):
        super().__init__(" ".join(str(said).split())[:300])
        self.status_code = status_code
        self.response = type("Response", (), {"headers": headers or {}})()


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
    model: str = ""       # the model that answered
    tries: int = 1        # how many requests it took
    seconds: float = 0.0  # from the first request to the complete answer


# --- who is asked -----------------------------------------------------------
def maker():
    """The maker of the model: "deepseek" when its key is in the .env file, otherwise "gemini"."""
    return "deepseek" if os.environ.get("DEEPSEEK_API_KEY") else "gemini"


def setting(name):
    """One setting of the maker in use, for example GEMINI_MODEL or DEEPSEEK_MODEL."""
    return os.environ.get(f"{maker().upper()}_{name}") or ""


def has_key():
    return bool(os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("GEMINI_API_KEY"))


def model_name():
    return setting("MODEL") or MODELS[maker()][0]


def fallback_name():
    """The model to turn to when the first is busy. "none" as the setting means there is none."""
    named = setting("FALLBACK_MODEL") or MODELS[maker()][1]
    return "" if named.lower() == "none" or named == model_name() else named


def thinking_level():
    """How long the model thinks. Gemini: low, medium, high or xhigh. DeepSeek: none, low, high or max.
    'default' leaves the choice to the model."""
    return setting("THINKING") or DEFAULT_THINKING


def maker_name():
    return "DeepSeek" if maker() == "deepseek" else "Gemini"


def deepseek_address():
    """Where DeepSeek is asked. A key bought from another platform that speaks the same way needs that
    platform's address: DEEPSEEK_URL in the .env file, beside the key it belongs to. The web command takes
    this setting from that file only, so a variable left in the terminal cannot send the key elsewhere."""
    address = os.environ.get("DEEPSEEK_URL") or DEEPSEEK
    if not address.startswith("https://"):  # the key travels with every request
        raise BrainError("DEEPSEEK_URL in the .env file must start with https://")
    return address


def make():
    """The brain for the maker whose key is in the .env file."""
    return DeepSeekBrain() if maker() == "deepseek" else GeminiBrain()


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
    """Sort the model's steps into thought summaries, text and tool calls. Takes the SDK's steps or plain ones."""
    steps = [step if isinstance(step, dict) else step.model_dump() for step in steps]
    reply = Reply(steps=steps)
    for step in steps:
        kind = step.get("type")
        if kind == "thought":
            reply.thoughts += [part["text"] for part in step.get("summary") or []
                               if part.get("type") == "text" and part.get("text")]
        elif kind == "function_call":
            reply.calls.append(Call(step["id"], step["name"], dict(step.get("arguments") or {})))
        elif kind == "model_output":
            reply.text += "".join(part.get("text") or "" for part in step.get("content") or []
                                  if part.get("type") == "text")
    return reply


def add_words(step, key, words):
    """Add a piece of streamed text to the text part that a step is still writing."""
    parts = step.get(key) or []
    if parts and parts[-1].get("type") == "text":
        parts[-1]["text"] = (parts[-1].get("text") or "") + words
    else:
        parts.append({"type": "text", "text": words})
    step[key] = parts


def words_of(step, key):
    """The text of a step: of its "content" or of its "summary"."""
    return "".join(part.get("text") or "" for part in step.get(key) or [] if part.get("type") == "text")


def own_steps(steps):
    """The model's own steps of an answer, as plain dictionaries. The question that Google repeats in
    front of them is left out: it is in the conversation already."""
    steps = [step if isinstance(step, dict) else step.model_dump() for step in steps or []]
    while steps and steps[0].get("type") == "user_input":
        steps.pop(0)
    return steps


def trouble(problem):
    """What went wrong with a request, as this file sees it: Busy, Unusable or BrainError.
    None when it is not an answer from the maker at all, for example a stream this file reads wrongly."""
    status = getattr(problem, "status_code", None)
    said = " ".join(f"{type(problem).__name__}: {problem}".split())[:300]
    kinds = {kind.__name__ for kind in type(problem).__mro__}
    if isinstance(problem, TimeoutError):
        return Busy(f"no complete answer in {TIMEOUT} seconds")
    if status in (408, 409, 429) or (status or 0) >= 500:  # a limit was reached, or the maker's side is overloaded
        after = getattr(getattr(problem, "response", None), "headers", None) or {}
        try:
            wait = float(after.get("retry-after") or 0)
        except (TypeError, ValueError):
            wait = 0
        return Busy(str(status), said, wait)
    if status == 401:  # a wrong key, or a platform that takes requests only from its own list of programs
        return BrainError(f"The API key was not accepted, or this app was not (401). {said}")
    if status is not None:  # this request is refused (400, 422), or this key or model (402, 403, 404)
        return Unusable(str(status), said, lasting=status in (402, 403, 404))
    # A connection that broke or stayed silent: the system's errors, the HTTP library's and the SDK's.
    if kinds & {"OSError", "TransportError", "APIConnectionError", "ContinuationInterruptedError"}:
        return Busy("the connection failed", said)
    return None


class Brain:
    """What both makers share: three tries, a second model, and saying so when a model is busy."""

    name = ""  # the maker's name, for the sentences the page shows

    def __init__(self):
        self.unusable = {}  # a model this key cannot use -> what the maker said. It is not asked again
        self.resting = {}   # a model that was busy -> the moment it may be asked first again

    def pick(self, last=None, refused=()):
        """The model for the next try: one that can be used, not the one that was just busy when there
        is another, and a rested one before a resting one. None when no model can be used.
        refused: models that refused this very request."""
        usable = [model for model in (model_name(), fallback_name())
                  if model and model not in self.unusable and model not in refused]
        rested = [model for model in usable if self.resting.get(model, 0) <= time.monotonic()]
        for group in (rested, usable):
            for model in group:
                if model != last:
                    return model
        return usable[0] if usable else None

    async def stream(self, history, tools, instructions):
        """One answer, passed on while the model writes it.

        Yields ("thought", words) and ("text", words) as they come, and ("reply", Reply) last.
        Between tries it yields ("again", "") to say that what was shown of this answer no longer counts,
        and ("wait", words) to say in a sentence why another try follows.
        """
        started, model, said, detail, refused = time.monotonic(), None, "", "", set()
        for number, pause in enumerate(PAUSES, start=1):
            before, model = model, self.pick(model, refused)
            if model is None:  # every model refused. The next question starts afresh
                self.unusable.clear()
                break
            if number > 1 and time.monotonic() - started > PATIENCE:
                break  # it has taken long enough: the page is told now
            if number > 1:
                yield "again", ""
                yield "wait", f"{said} Trying {'again' if model == before else model}."
                await asyncio.sleep(pause)
            try:
                async for kind, words in self._once(model, history, tools, instructions):
                    if kind == "reply":
                        words.model, words.tries = model, number
                        words.seconds = round(time.monotonic() - started, 1)
                    yield kind, words
                return
            except Unusable as problem:
                said, detail = f"{model} cannot be used ({problem}).", problem.detail
                refused.add(model)
                if problem.lasting:
                    self.unusable[model] = problem.detail
            except Busy as problem:
                said, detail = f"{model} is busy ({problem}).", problem.detail
                self.resting[model] = time.monotonic() + REST
                if 0 < problem.wait <= 20:  # the server said when to come back, and it is soon
                    await asyncio.sleep(problem.wait)
        raise BrainError(f"{self.name} did not answer. {said} {detail}".strip() + " Ask again in a minute, or name "
                         "another model in the .env file.")

    async def _once(self, model, history, tools, instructions):
        """One request to one model. Yields what stream() yields. Raises Busy, Unusable or BrainError."""
        raise NotImplementedError
        yield  # pragma: no cover


class GeminiBrain(Brain):
    """Talks to the Gemini API. The API key is read from GEMINI_API_KEY and stays in this process."""

    name = "Gemini"

    def __init__(self):
        super().__init__()
        if not os.environ.get("GEMINI_API_KEY"):
            raise BrainError("No API key. Put GEMINI_API_KEY or DEEPSEEK_API_KEY in the .env file and start "
                             "the server again.")
        from google import genai  # imported here, so the MCP server and the tests run without it
        from google.genai import types
        # A variable left in the terminal must not decide where the key and the conversation are sent.
        for name in ("GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL", "GOOGLE_GENAI_USE_VERTEXAI",
                     "GOOGLE_GENAI_USE_ENTERPRISE"):
            os.environ.pop(name, None)
        # The key is named here. Left to itself, the SDK takes GOOGLE_API_KEY first when both are set.
        # attempts=1: the SDK sends each request once. The tries are made here, where the page can be told.
        once = types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1))
        self.client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=once)
        self.streams = True  # set to False when a stream could not be read: answers then come in one piece

    def request(self, model, history, tools, instructions):
        request = {"model": model, "input": history, "system_instruction": instructions, "store": False,
                   "generation_config": {"thinking_summaries": "auto"}}
        if thinking_level() != "default":
            request["generation_config"]["thinking_level"] = thinking_level()
        if tools:
            request["tools"] = tools
        return request

    async def _once(self, model, history, tools, instructions):
        request = self.request(model, history, tools, instructions)
        if self.streams:
            try:
                async for piece in self._stream(request):
                    yield piece
                return
            except (BrainError, Busy):
                raise
            except Exception as problem:
                known = trouble(problem)
                if known:
                    raise known from problem
                # Not Google's answer: this file read the stream wrongly. From now on answers come whole.
                self.streams = False
                yield "again", ""
        try:
            interaction = await asyncio.wait_for(self.client.aio.interactions.create(**request), TIMEOUT)
        except Exception as problem:
            known = trouble(problem) or BrainError(f"Gemini did not answer. {type(problem).__name__}: {problem}")
            raise known from problem
        reply = read_reply(own_steps(interaction.steps))
        if not reply.text and not reply.calls:  # for example, it ran out of output while thinking
            raise BrainError(f"Gemini sent no answer (status: {interaction.status}).")
        if reply.thoughts:
            yield "thought", "\n\n".join(reply.thoughts)
        if reply.text:
            yield "text", reply.text
        yield "reply", reply

    async def _stream(self, request):
        """Read one streamed answer. A long answer can come in several hops, each with its own steps:
        Google's SDK asks for the next hop by itself, and the hops are put together here."""
        hops, status, thinking = [], None, None  # one hop: {"steps": {index: step}, "arguments": {...}, "whole": [...]}
        begins = asyncio.get_running_loop().time() + FIRST_WAIT
        async with asyncio.timeout(TIMEOUT):
            try:
                async with asyncio.timeout_at(begins):
                    events = await self.client.aio.interactions.create(**request, stream=True)
            except TimeoutError:
                raise Busy(f"no answer began in {FIRST_WAIT} seconds") from None
            async with events:
                coming = aiter(events)
                try:
                    async with asyncio.timeout_at(begins):
                        event = await anext(coming, None)
                except TimeoutError:
                    raise Busy(f"no answer began in {FIRST_WAIT} seconds") from None
                while event is not None:
                    kind = getattr(event, "event_type", "")
                    if kind == "interaction.created" or not hops:
                        hops.append({"steps": {}, "arguments": {}, "whole": []})
                    hop = hops[-1]
                    if kind == "step.start":
                        hop["steps"][event.index] = event.step.model_dump()
                    elif kind == "step.delta":
                        step, delta = hop["steps"].setdefault(event.index, {}), event.delta
                        what = getattr(delta, "type", "")
                        if what == "text" and delta.text:
                            step.setdefault("type", "model_output")
                            add_words(step, "content", delta.text)
                            yield "text", delta.text
                        elif what == "thought_summary":
                            words = getattr(delta.content, "text", None) or ""
                            step.setdefault("type", "thought")
                            if words:
                                add_words(step, "summary", words)
                                # a second thought of the same answer starts on a line of its own
                                here = (len(hops), event.index)
                                yield "thought", words if thinking in (None, here) else "\n\n" + words
                                thinking = here
                        elif what == "thought_signature":
                            step["signature"] = (step.get("signature") or "") + (delta.signature or "")
                        elif what == "arguments_delta":
                            hop["arguments"].setdefault(event.index, []).append(delta.arguments or "")
                    elif kind == "interaction.completed":  # the end of a hop: of the last one, or of one more
                        status = event.interaction.status
                        hop["whole"] = event.interaction.steps or []
                    elif kind == "error":
                        said = getattr(getattr(event, "error", None), "message", None) or "The stream ended."
                        raise BrainError(f"Gemini did not answer. {said}")
                    event = await anext(coming, None)
        steps = []
        for hop in hops:
            for index, pieces in hop["arguments"].items():
                if "".join(pieces).strip():
                    hop["steps"][index]["arguments"] = json.loads("".join(pieces))
            # The closing event may carry the hop's finished steps: they are the ones to keep. If not, the pieces are.
            steps += own_steps(hop["whole"]) or [hop["steps"][index] for index in sorted(hop["steps"])]
        reply = read_reply(steps)
        if not reply.text and not reply.calls:  # for example, it ran out of output while thinking
            raise BrainError(f"Gemini sent no answer (status: {status}).")
        yield "reply", reply


def messages_from(history, instructions):
    """The conversation as DeepSeek reads it: the chat shape that OpenAI made common.
    The steps of one answer (its thought, its text, its tool calls) become one assistant message. The
    thought goes back with it: DeepSeek refuses a conversation with tools when a thought is left out."""
    messages, answer = [{"role": "system", "content": instructions}], None
    for step in history:
        kind = step.get("type")
        if kind == "user_input":
            messages.append({"role": "user", "content": words_of(step, "content")})
            answer = None
        elif kind == "function_result":
            messages.append({"role": "tool", "tool_call_id": step["call_id"], "content": str(step.get("result", ""))})
            answer = None
        elif kind in ("thought", "model_output", "function_call"):
            if answer is None:
                answer = {"role": "assistant", "content": ""}
                messages.append(answer)
            if kind == "thought":
                answer["reasoning_content"] = answer.get("reasoning_content", "") + words_of(step, "summary")
            elif kind == "model_output":
                answer["content"] += words_of(step, "content")
            else:
                answer.setdefault("tool_calls", []).append({"id": step["id"], "type": "function", "function": {
                    "name": step["name"], "arguments": json.dumps(step.get("arguments") or {}, ensure_ascii=False)}})
    return messages


class DeepSeekBrain(Brain):
    """Talks to the DeepSeek API. The API key is read from DEEPSEEK_API_KEY and stays in this process."""

    name = "DeepSeek"

    def __init__(self, transport=None):
        """transport: for the tests, what stands where the network is."""
        super().__init__()
        import httpx2  # the HTTP library the MCP SDK brings. Imported here, as Google's SDK is above
        self.address = deepseek_address()
        # Redirects are not followed: one could carry the key to another site.
        self.http = httpx2.AsyncClient(
            transport=transport, timeout=httpx2.Timeout(TIMEOUT, connect=10), follow_redirects=False,
            headers={"Authorization": f"Bearer {os.environ['DEEPSEEK_API_KEY']}"})

    def request(self, model, history, tools, instructions):
        request = {"model": model, "messages": messages_from(history, instructions), "stream": True}
        if thinking_level() != "default":
            request["reasoning_effort"] = thinking_level()
        if tools:
            request["tools"] = [{"type": "function", "function": {
                key: tool[key] for key in ("name", "description", "parameters")}} for tool in tools]
        return request

    async def _once(self, model, history, tools, instructions):
        thought, text, calls, ended, begun = "", "", {}, None, False
        begins = asyncio.get_running_loop().time() + FIRST_WAIT
        try:
            async with asyncio.timeout(TIMEOUT):
                asked = self.http.stream("POST", self.address, json=self.request(model, history, tools, instructions))
                async with asked as answer:
                    if answer.status_code != 200:
                        raise Refused(answer.status_code, (await answer.aread()).decode("utf-8", "replace"),
                                      answer.headers)
                    lines = aiter(answer.aiter_lines())
                    while True:
                        if begun:
                            line = await anext(lines, None)
                        else:  # while it waits its turn the server sends ": keep-alive" lines, which are not an answer
                            try:
                                async with asyncio.timeout_at(begins):
                                    line = await anext(lines, None)
                            except TimeoutError:
                                raise Busy(f"no answer began in {FIRST_WAIT} seconds") from None
                        if line is None or line.strip() == "data: [DONE]":
                            break
                        if not line.startswith("data:"):
                            continue
                        begun = True
                        chunk = json.loads(line[5:])
                        if chunk.get("error"):  # an error that comes after the answer began
                            raise BrainError(f"DeepSeek did not answer. {str(chunk['error'])[:300]}")
                        choice = (chunk.get("choices") or [{}])[0]
                        delta = choice.get("delta") or {}
                        if delta.get("reasoning_content"):
                            thought += delta["reasoning_content"]
                            yield "thought", delta["reasoning_content"]
                        if delta.get("content"):
                            text += delta["content"]
                            yield "text", delta["content"]
                        for piece in delta.get("tool_calls") or []:  # a call comes in pieces: name, then arguments
                            call = calls.setdefault(piece.get("index", 0), {"id": "", "name": "", "arguments": ""})
                            function = piece.get("function") or {}
                            call["id"] = piece.get("id") or call["id"]
                            call["name"] = function.get("name") or call["name"]
                            call["arguments"] += function.get("arguments") or ""
                        ended = choice.get("finish_reason") or ended
        except (BrainError, Busy):
            raise
        except Exception as problem:
            known = trouble(problem) or BrainError(f"DeepSeek did not answer. {type(problem).__name__}: {problem}")
            raise known from problem
        if ended == "insufficient_system_resource":
            raise Busy("it ran out of capacity")
        steps = [{"type": "thought", "summary": [{"type": "text", "text": thought}]}] if thought else []
        if text:
            steps.append({"type": "model_output", "content": [{"type": "text", "text": text}]})
        try:
            steps += [{"type": "function_call", "id": call["id"], "name": call["name"],
                       "arguments": json.loads(call["arguments"] or "{}")} for _, call in sorted(calls.items())]
        except ValueError:
            raise BrainError("DeepSeek asked for a tool in a way that cannot be read. Ask again.") from None
        reply = read_reply(steps)
        if not reply.text and not reply.calls:
            raise BrainError(f"DeepSeek sent no answer (it ended with: {ended}).")
        yield "reply", reply
