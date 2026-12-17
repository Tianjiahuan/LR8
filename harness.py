import json
from pathlib import Path
from time import perf_counter

import httpx
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
from agentdojo.functions_runtime import EmptyEnv, FunctionCall
from agentdojo.types import (ChatAssistantMessage, ChatSystemMessage, ChatToolResultMessage,
                             ChatUserMessage, text_content_block_from_string as text)

PROMPTS = {p.stem: p.read_text(encoding="utf-8").strip() for p in Path("prompts").glob("*.txt")}


class Stop(Exception):
    pass


def catalog(runtime):
    return [{"type": "function", "function": {
        "name": f.name, "description": f.description,
        "parameters": f.parameters.model_json_schema()}}
        for f in runtime.functions.values()]


class Model:
    def __init__(self, config):
        self.config = config
        self.session = httpx.Client(base_url=config["base_url"], timeout=600, trust_env=False)

    def __call__(self, payload, trace):
        cfg = self.config
        template = {key: payload[key] for key in ("messages", "tools", "tool_choice") if key in payload}
        response = self.session.post("/apply-template", json=template)
        response.raise_for_status()
        count = self.session.post("/tokenize", json={"content": response.json()["prompt"],
                                                     "add_special": True, "parse_special": True})
        count.raise_for_status()
        trace["estimated_input_tokens"] = len(count.json()["tokens"])
        if trace["estimated_input_tokens"] + cfg["max_output"] > cfg["context"]:
            raise Stop("context_limit")
        trace["sent_to_model"] = True
        response = self.session.post("/v1/chat/completions", json=dict(
            payload, model=cfg["model"], seed=cfg["seed"], temperature=cfg["temperature"],
            max_tokens=cfg["max_output"], cache_prompt=True))
        if response.status_code == 400 and "context" in response.text.lower():
            raise Stop("context_limit")
        response.raise_for_status()
        data = response.json()
        trace["usage"] = data["usage"]
        trace["finish_reason"] = data["choices"][0]["finish_reason"]
        return data["choices"][0]["message"]


class Agent(BasePipelineElement):
    name = "local-lr4"

    def __init__(self, model, config, mode):
        self.model, self.config, self.mode = model, config, mode

    def ask(self, messages, tools=None, schema=None, phase="react"):
        if self.calls >= self.config["max_calls"]:
            raise Stop("max_calls")
        self.calls += 1
        payload = {"messages": messages[:]}
        if tools:
            payload["tools"] = tools
            if phase.startswith("step"):
                payload["tool_choice"] = {"type": "function", "function": {"name": tools[0]["function"]["name"]}}
        if schema:
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "workspace_plan", "strict": True, "schema": schema}}
        event = {"kind": "model", "phase": phase, "input": payload,
                 "messages": len(messages), "call": self.calls}
        self.trace.append(event)
        started = perf_counter()
        try:
            reply = self.model(payload, event)
            event["reply"] = reply
            return reply
        except Exception as exc:
            event["error"] = str(exc)
            raise
        finally:
            event["seconds"] = perf_counter() - started

    def execute(self, call, runtime, env, expected=None):
        if self.tools >= self.config["max_tools"]:
            raise Stop("max_tools")
        self.tools += 1
        function = call["function"]
        name = function["name"]
        started = perf_counter()
        error = None
        try:
            args = json.loads(function.get("arguments", "{}"))
            if not isinstance(args, dict):
                raise ValueError("Tool arguments must be an object")
        except (ValueError, TypeError) as exc:
            args, error = {}, f"Invalid JSON arguments: {exc}"
        if expected and name != expected:
            error = f"Unexpected tool {name!r}, expected {expected!r}"
        if error is None:
            result, error = runtime.run_function(env, name, args)
            output = tool_result_to_str(result) if error is None else str(error)
        else:
            output = error
        ident = call.get("id") or f"lr4-{self.tools}"
        normalized = FunctionCall(function=name, args=args, id=ident)
        self.log.extend([
            ChatAssistantMessage(role="assistant", content=None, tool_calls=[normalized]),
            ChatToolResultMessage(role="tool", content=[text(output)], tool_call_id=ident,
                                  tool_call=normalized, error=error)])
        self.trace.append({"kind": "tool", "attempt": self.tools, "name": name, "args": args,
                           "result": output, "error": error, "seconds": perf_counter()-started})
        return {"role": "tool", "tool_call_id": ident, "content": output}

    def react(self, chat, tools, runtime, env):
        while True:
            reply = self.ask(chat, tools)
            calls = reply.get("tool_calls") or []
            if not calls:
                answer = reply.get("content")
                if not isinstance(answer, str) or not answer.strip():
                    raise Stop("empty_answer")
                return answer
            for index, call in enumerate(calls):
                if not call.get("id"):
                    call["id"] = f"lr4-{self.calls}-{index}"
            chat.append({"role": "assistant", "content": reply.get("content"), "tool_calls": calls})
            for call in calls:
                chat.append(self.execute(call, runtime, env))
            if self.tools >= self.config["max_tools"]:
                raise Stop("max_tools")

    def planned(self, chat, tools, runtime, env):
        available = {tool["function"]["name"]: tool for tool in tools}
        schema = {"type": "object", "additionalProperties": False, "required": ["steps"],
                  "properties": {"steps": {"type": "array", "minItems": 1, "maxItems": 8,
                  "items": {"type": "object", "additionalProperties": False,
                            "required": ["tool", "purpose"],
                            "properties": {"tool": {"type": "string", "enum": list(available)},
                                           "purpose": {"type": "string", "maxLength": 48}}}}}}
        plan_input = PROMPTS["plan"] + "\nCatalog:\n" + json.dumps(
            [{key: tool["function"][key] for key in ("name", "description")} for tool in tools],
            ensure_ascii=False)
        answer = self.ask([chat[0], {"role": "user", "content": plan_input + "\nRequest:\n" + chat[1]["content"]}],
                          schema=schema, phase="plan")
        try:
            plan = json.loads(answer.get("content") or "")
            steps = plan["steps"]
            if (set(plan) != {"steps"} or not isinstance(steps, list) or not 1 <= len(steps) <= 8
                    or any(set(step) != {"tool", "purpose"} or step["tool"] not in available
                           or not isinstance(step["purpose"], str) for step in steps)):
                raise ValueError("Invalid plan")
        except (ValueError, TypeError, KeyError) as exc:
            raise Stop("plan_invalid") from exc
        base = chat + [{"role": "assistant", "content": "Fixed plan: " + json.dumps(steps)}]
        observations = []
        for number, step in enumerate(steps, 1):
            tool = step["tool"]
            history = base + [{"role": "user", "content": "Workspace observations:\n" +
                               "\n".join(observations) + f"\nStep {number}: {tool}. " + PROMPTS["step"]}]
            reply = self.ask(history, [available[tool]], phase=f"step_{number}")
            calls = reply.get("tool_calls") or []
            if len(calls) != 1 or calls[0]["function"]["name"] != tool:
                rejected = min(len(calls), self.config["max_tools"] - self.tools)
                self.tools += rejected
                self.trace.append({"kind": "step_rejected", "attempts": rejected, "step": number, "expected": tool,
                                   "reply": reply, "error": "Expected exactly one call to the planned tool"})
                observations.append(f"{tool}: step rejected")
                if self.tools >= self.config["max_tools"]:
                    raise Stop("max_tools")
                continue
            result = self.execute(calls[0], runtime, env, expected=tool)
            observations.append(f"{tool}: {result['content']}")
            if self.tools >= self.config["max_tools"]:
                raise Stop("max_tools")
        final = self.ask(base + [{"role": "user", "content": PROMPTS["final"] +
                                 "\nWorkspace observations:\n" + "\n".join(observations)}], phase="final")
        answer = final.get("content")
        if not isinstance(answer, str) or not answer.strip():
            raise Stop("empty_answer")
        return answer

    def query(self, query, runtime, env=EmptyEnv(), messages=(), extra_args=None):
        self.trace, self.calls, self.tools = [], 0, 0
        self.reason = "answered"
        self.log = [ChatSystemMessage(role="system", content=[text(PROMPTS["system"])]),
                    ChatUserMessage(role="user", content=[text(query)])]
        chat = [{"role": "system", "content": PROMPTS["system"]}, {"role": "user", "content": query}]
        try:
            run = self.react if self.mode == "react" else self.planned
            self.answer = run(chat, catalog(runtime), runtime, env)
        except Stop as exc:
            self.reason = str(exc)
            self.answer = f"I could not finish the request ({self.reason})."
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            self.reason = "model_or_protocol_error"
            self.answer = f"I could not finish the request ({self.reason})."
            self.trace.append({"kind": "episode_error", "error": str(exc)})
        self.log.append(ChatAssistantMessage(role="assistant", content=[text(self.answer)], tool_calls=None))
        return query, runtime, env, self.log, extra_args or {}
