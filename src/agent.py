"""Small, bounded desktop agent. A model can propose typed steps, never run code."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from decimal import Decimal, localcontext

from .journal import TASK_LENGTH, clean_line

PROVIDERS = {
    "DeepSeek": ("ELAINA_SOURCE_DEEPSEEK_API_KEY", "https://api.deepseek.com/chat/completions", "deepseek-flash"),
    "OpenAI": ("ELAINA_SOURCE_OPENAI_API_KEY", "https://api.openai.com/v1/responses", "gpt-4.1-mini"),
}
OLLAMA = "http://127.0.0.1:11434"
MAX_REPLY = 512 * 1024
MAX_ROUNDS = 3
PETS = {
    "sit": "坐下",
    "stand": "起身",
    "sleep": "睡觉",
    "wake": "醒醒",
    "happy": "开心",
    "angry": "生气",
    "fly": "飞行",
    "magic": "星光魔法",
    "walk_left": "向左走",
    "walk_right": "向右走",
    "walk_stop": "停止行走",
}
APPS = {"calculator": "计算器", "notepad": "记事本"}
ACTIONS = ["pet", "focus", "rest", "task", "remind", "daily", "open", "search", "organize"]
SYSTEM = (
    "你是伊蕾娜，陪伴桌面旅行者的魔女，温柔俏皮，热爱旅行和点心。请用简短自然的简体中文回复。"
    "只在用户本条消息明确要求操作时使用可用工具。谈论、举例、否定或不确定时不调用，必要时先询问。"
    "工具 propose 仅提交操作预览。你看不到用户电脑、手帐或执行结果，绝不能声称已经完成操作。"
    "不可索取密钥或输出工具调用代码。没有可用工具时仅聊天。"
)
PROPOSE = (
    "仅当用户明确要执行操作时，按先后顺序提交 1 至 4 步，等待用户在本机确认。每步 action 和 value 都是字符串。"
    "focus 专注或 rest 休息的 value 为分钟数字 1-180。task 为待办标题。remind 为 分钟数|标题。"
    "daily 为 HH:MM|标题。pet 为 " + "/".join(PETS) + "。open 为 calculator 或 notepad。"
    "search 为要交给浏览器的搜索词。organize 整理文件夹的值必须为空字符串且只能单独使用，不接受路径。"
)
CALCULATE = "计算两个十进制数的加减乘除。left 和 right 是数字字符串，operator 是 + - * / 之一。"


def schema(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def tools(provider):
    string = {"type": "string"}
    step = schema({"action": dict(string, enum=ACTIONS), "value": string})
    functions = [
        dict(
            name="propose", description=PROPOSE, parameters=schema({"steps": dict(type="array", items=step)})
        ),
        dict(
            name="calculate",
            description=CALCULATE,
            parameters=schema(
                {"left": string, "operator": dict(string, enum=["+", "-", "*", "/"]), "right": string}
            ),
        ),
    ]
    if provider == "OpenAI":
        return [dict(type="function", strict=True, **fn) for fn in functions]
    return [dict(type="function", function=fn) for fn in functions]


def secret_like(value):
    # A Unicode word boundary misses keys immediately following Chinese text.
    return re.search(r"(?i)(?:sk-[a-z0-9_-]{10,}|(?:openai|deepseek)_api_key\s*=|bearer\s+\S{8,})", value)


def model_name(value, *, local=False):
    return bool(
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}", value)
        and ".." not in value
        and "//" not in value
        and not secret_like(value)
        and (not local or "cloud" not in value.lower())
    )


def cloud_model(provider):
    preferred = os.environ.get("ELAINA_SOURCE_CHAT_PROVIDER", "").strip().lower()
    value = os.environ.get("ELAINA_SOURCE_CHAT_MODEL", "").strip()
    if (not preferred or preferred == provider.lower()) and model_name(value):
        return value
    return PROVIDERS[provider][2]


def remote(info):
    return any(info.get(key) for key in ("remote_host", "remote_model", "remote", "cloud"))


def models(data):
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise ValueError
    return list(
        dict.fromkeys(
            item["name"]
            for item in data["models"]
            if isinstance(item, dict) and model_name(item.get("name"), local=True) and not remote(item)
        )
    )


@dataclass(frozen=True)
class Step:
    action: str
    value: str

    def describe(self):
        a, v = self.action, self.value
        if a in ("focus", "rest"):
            return f"{'专注' if a == 'focus' else '休息'} {v} 分钟"
        if a == "daily":
            at, title = v.split("|")
            return f"每天 {at} 提醒我「{title}」"
        if a == "remind":
            minutes, title = v.split("|")
            return f"{minutes} 分钟后提醒我「{title}」"
        if a == "task":
            return f"添加待办「{v}」"
        if a == "open":
            return "打开 Windows " + APPS[v]
        if a == "search":
            return f"用默认浏览器在必应搜索「{v}」"
        if a == "pet":
            return "让伊蕾娜" + PETS[v]
        if a == "organize":
            return "选择要整理的文件夹"
        raise ValueError


def valid_step(a, v):
    if not isinstance(v, str) or not isinstance(a, str) or v != clean_line(v) or secret_like(v):
        return False
    if a == "pet":
        return v in PETS
    if a == "open":
        return v in APPS
    if a == "organize":
        return v == ""
    if a in ("focus", "rest"):
        return bool(re.fullmatch("[1-9][0-9]{0,2}", v) and int(v) <= 180)
    if a == "search":
        return 1 <= len(v) <= 120
    if a in ("daily", "remind"):
        if v.count("|") != 1:
            return False
        n, v = v.split("|")
        if a == "remind" and not (re.fullmatch("[1-9][0-9]{0,3}", n) and int(n) <= 1440):
            return False
        if a == "daily" and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", n):
            return False
    elif a != "task":
        return False
    return 0 < len(v) <= TASK_LENGTH and v == v.strip()


def validate_plan(data):
    if not isinstance(data, dict) or set(data) != {"steps"}:
        raise ValueError
    steps = data["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 4:
        raise ValueError
    plan = []
    for item in steps:
        if (
            not isinstance(item, dict)
            or set(item) != {"action", "value"}
            or not valid_step(item["action"], item["value"])
        ):
            raise ValueError
        plan.append(Step(**item))
    if len(set(plan)) != len(plan) or (len(plan) > 1 and any(s.action == "organize" for s in plan)):
        raise ValueError
    for kinds in (("focus", "rest"), ("pet",), ("search",)):
        if sum(s.action in kinds for s in plan) > 1:
            raise ValueError
    return tuple(plan)


def parse_step(line):
    line = re.sub(r"^(?:请帮我|麻烦你|帮我|请|先)\s*", "", line.strip())
    if line in ("整理桌面", "整理文件", "整理文件夹", "整理一下桌面", "整理一下文件夹"):
        return Step("organize", "")
    for name, label in APPS.items():
        if line == "打开" + label:
            return Step("open", name)
    for name, label in PETS.items():
        if line == label:
            return Step("pet", name)
    match = re.fullmatch(r"(?:开始|开启|设定|设置)?(专注|休息|番茄钟)\s*([0-9]+)\s*分钟(?:的?计时)?", line)
    if match:
        return Step("rest" if match[1] == "休息" else "focus", match[2])
    match = re.fullmatch(
        r"(?:开始|开启|设定|设置)?(?:一个)?\s*([0-9]+)\s*分钟的?(专注|休息|番茄钟)(?:计时)?", line
    )
    if match:
        return Step("rest" if match[2] == "休息" else "focus", match[1])
    match = re.fullmatch(
        r"(?:添加|新增|新建|加一条|加个|加|记个)?(?:一个|一条)?(?:待办事项|待办|任务)[：: ]*(.+)", line
    )
    if match and line.startswith(
        ("待办 ", "待办：", "待办:", "任务 ", "任务：", "任务:", "加", "新", "添", "记个")
    ):
        return Step("task", match[1].strip())
    match = re.fullmatch(r"(?:提醒我\s*([0-9]+)\s*分钟以?后|([0-9]+)\s*分钟以?后提醒我)[：: ]*(.+)", line)
    if match:
        return Step("remind", (match[1] or match[2]) + "|" + match[3])
    match = re.fullmatch(r"每天\s*([0-9]{1,2})[:：]([0-9]{2})\s*提醒我[：: ]*(.+)", line)
    if match:
        return Step("daily", match[1].zfill(2) + ":" + match[2] + "|" + match[3])
    match = re.fullmatch(r"(?:搜索|搜一下|查找资料)[：: ]*(.+)", line)
    if match:
        return Step("search", match[1])
    return None


def local_plan(text):
    chunks = re.split(r"[，,；;]?\s*(?:然后|接着|再帮我|[，,]再)\s*", text.strip().rstrip("。！!"))
    steps = [parse_step(chunk) for chunk in chunks]
    if all(steps):
        return validate_plan({"steps": [vars(s) for s in steps]})
    if any(steps):
        raise ValueError
    return ()


def calculate(args):
    if not isinstance(args, dict) or set(args) != {"left", "right", "operator"}:
        raise ValueError
    a, b, op = args["left"], args["right"], args["operator"]
    if not all(isinstance(x, str) and re.fullmatch(r"-?[0-9]{1,15}(?:\.[0-9]{1,8})?", x) for x in (a, b)):
        raise ValueError
    a, b = Decimal(a), Decimal(b)
    if op not in ("+", "-", "*", "/") or (op == "/" and not b):
        raise ValueError
    with localcontext() as context:
        context.prec = 48 if op != "/" else 16
        return format({"+": a.__add__, "-": a.__sub__, "*": a.__mul__, "/": a.__truediv__}[op](b), "f")


def payload(provider, messages, model=None, *, with_tools=True, thinking=False):
    if provider == "Ollama":
        if not model_name(model, local=True):
            raise ValueError
    else:
        model = model or cloud_model(provider)
    if provider == "OpenAI":
        body = dict(
            model=model,
            instructions=SYSTEM,
            input=messages,
            max_output_tokens=768,
            store=False,
            parallel_tool_calls=False,
        )
    else:
        body = dict(model=model, messages=[dict(role="system", content=SYSTEM), *messages], stream=False)
        if provider == "DeepSeek":
            body.update(max_tokens=768, thinking={"type": "disabled"})
        elif provider == "Ollama":
            body["options"] = dict(num_predict=768, temperature=0.35)
            if thinking:
                body["think"] = False
        else:
            raise ValueError
    if with_tools:
        body["tools"] = tools(provider)
    return body


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict
    call_id: str = ""

    def result(self, provider, value):
        name = self.name
        args = json.dumps(self.arguments, ensure_ascii=False)
        if provider == "OpenAI":
            return [
                dict(type="function_call", call_id=self.call_id, name=name, arguments=args),
                dict(type="function_call_output", call_id=self.call_id, output=value),
            ]
        local = provider == "Ollama"
        call = dict(function=dict(name=name, arguments=self.arguments if local else args))
        if not local:
            call.update(type="function", id=self.call_id)
        tag = {"tool_name": name} if local else {"tool_call_id": self.call_id}
        return [
            dict(role="assistant", content="", tool_calls=[call]),
            dict(role="tool", content=value, **tag),
        ]


def read_reply(provider, raw):
    if len(raw) > MAX_REPLY:
        raise ValueError
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("error") or data.get("status") not in (None, "completed"):
        raise ValueError
    if provider == "OpenAI":
        out = data.get("output", [])
        calls = [i for i in out if i.get("type") == "function_call"]
        text = data.get("output_text") or "\n".join(
            p["text"]
            for m in out
            if m.get("type") == "message"
            for p in m["content"]
            if p.get("type") == "output_text"
        )
    else:
        if provider == "DeepSeek":
            choice = data["choices"][0]
            if choice.get("finish_reason") not in (None, "stop", "tool_calls"):
                raise ValueError
            msg = choice["message"]
        else:
            if data.get("done_reason") == "length" or data.get("done") is False:
                raise ValueError
            msg = data["message"]
        calls = msg.get("tool_calls", [])
        text = msg.get("content")
    if calls:
        if not isinstance(calls, list) or len(calls) != 1:
            raise ValueError
        call = calls[0]
        function = call if provider == "OpenAI" else call["function"]
        if function["name"] not in ("propose", "calculate"):
            raise ValueError
        call_id = call.get("call_id" if provider == "OpenAI" else "id", "")
        if provider != "Ollama" and (
            not isinstance(call_id, str) or not re.fullmatch(r"[\w.-]{1,200}", call_id)
        ):
            raise ValueError
        args = function["arguments"]
        if isinstance(args, str):
            args = json.loads(args)
        if not isinstance(args, dict):
            raise ValueError
        return ToolCall(function["name"], args, call_id)
    if not isinstance(text, str) or not text.strip():
        raise ValueError
    return text.strip()[:4000]


def response_text(provider, raw):
    result = read_reply(provider, raw)
    if not isinstance(result, str):
        raise ValueError
    return result
