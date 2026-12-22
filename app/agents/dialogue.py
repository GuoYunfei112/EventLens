"""Per-request conversation. No global message history or tool execution."""

import os
import re
import threading
from pathlib import Path
from . import model_api

WEIGHTS = os.getenv("EVENTLENS_GGUF", "")
AVAILABLE = bool(WEIGHTS and Path(WEIGHTS).is_file())
_lock = threading.Lock()
_model = None
SYSTEM = """你是 EventLens 网站的中文研究助理。请自然地回答最新的问题，优先参考上文。可以闲聊、改写和解释。只回答被问到的事，中文尽量简明。
这次对话附有最近几轮的真实记录。若用户追问上文，请直接从上文找出对应信息作答，不要复述问题。用户提到新的名称后以最新的为准。
只在用户问网站相关问题时使用下列资料，其他话题可正常交流。
- 这里是自由对话。需要调取数据、计算数值时，请用户点「研究分析」。自由对话不能联网或执行分析，不捏造数值和操作，不提供投资建议。
- 研究分析支持本地四指数与可选联网个股、公开资讯。个股建议写明交易所和代码。只有看到工具返回的证据才可报告计算结果，区分数据、推断和缺口。
- 自主研究由模型根据工具结果继续选择下一步，受轮数与时间限制。原版协作提供专项研究。自由对话可解释近期摘要，不具备完整历史报告。
- 预测由单独的L2逻辑回归按日重训，使用最多504个已知结果的样本。特征为1、5、20日对数收益、20日波动率和相对成交量。上涨概率达到50%判涨，方向准确率统计此前最多252次预测。更换语言模型不改变结果。
- 小组研究为春节复市、金融委会议、九二四政策。双差比较创业板和沪深300的前后变化之差，断点看分界跳跃。两者口径有别。海外工具变量偏弱，不宜作强因果结论。"""


def _get_model():
    """Call only under _lock, sharing one set of weights between planning and chat."""
    global _model
    if _model is None:
        from llama_cpp import Llama

        _model = Llama(model_path=WEIGHTS, n_ctx=6144, n_gpu_layers=-1, verbose=False)
    return _model


def labels(messages, grammar):
    from llama_cpp import LlamaGrammar

    with _lock:
        result = _get_model().create_chat_completion(
            messages=messages,
            grammar=LlamaGrammar.from_string(grammar, verbose=False),
            max_tokens=72,
            temperature=0,
            repeat_penalty=1.0,
            seed=91,
        )
        return result["choices"][0]["message"]["content"]


def chat(question, history, lead=None, *, study=None):
    from .conversation import guide, reply

    context = SYSTEM
    if not lead and len(question) <= 200:
        facts = guide(question, {})
        if facts and facts["topic"] in {
            "intro",
            "api",
            "agents",
            "data",
            "models",
            "term",
            "book",
            "timing",
        }:
            note = facts["answer"].split("点下面")[0]
            context += "\n当前问题的产品资料如下，请按用户的表达要求作答。\n" + note
    messages = [{"role": "system", "content": context}]
    if isinstance(history, list):
        for pair in history[-4:]:
            if (
                isinstance(pair, list)
                and len(pair) == 2
                and all(isinstance(v, str) for v in pair)
            ):
                for role, val in zip(("user", "assistant"), pair):
                    messages.append(
                        {"role": role, "content": val[: 400 if lead else 200]}
                    )
    messages.append({"role": "user", "content": question})
    for item in messages:
        item["content"] = re.sub(r"<\|.*?\|>", "", item["content"])
    try:
        if lead:
            text = model_api.ask(
                lead, context, messages[-1]["content"], 768, turns=messages[1:-1]
            )
            label = "自由对话 · " + lead.model
        elif AVAILABLE:
            with _lock:
                model = _get_model()
                # Keep product facts out of unrelated memory and writing tasks.
                if len(messages) > 2 and not re.search(
                    r"指数|行情|市场|数据|个股|成交|研[究报]|政策|网站|功能|平台|模型|你.{0,7}(干|能|什么|谁|做|介绍|作用|本事|擅长)|介绍|复盘|差分|双差|断点|事件|股|收益|涨|跌|agent|eventlens|预测|盲测|分析|稳健|检验|分工|负责",
                    question,
                    re.I,
                ):
                    messages[0]["content"] = (
                        SYSTEM.split("只在用户问网站")[0]
                        + "你不能联网、调用工具、给出投资建议或编造行情。"
                    )
                if len(messages) > 2:
                    # This small model resolves references more reliably with an explicit transcript.
                    transcript = "\n".join(
                        ("用户：" if msg["role"] == "user" else "助手：")
                        + msg["content"]
                        for msg in messages[1:-1]
                    )
                    prompt = (
                        "对话记录（仅供参考）\n"
                        + transcript
                        + "\n请你根据记录直接回答以下新问题，不要重复问题，只给出答复。\n新问题："
                        + messages[-1]["content"]
                    )
                    messages = [messages[0], {"role": "user", "content": prompt}]
                if study and len(messages) > 1:
                    # Give the small local explainer only the active study, independent of unrelated product text.
                    messages[0]["content"] = (
                        "你是研究助理，结合最后一次已完成的研究回答用户，不需要重算。直接说结论，再用两三句解释。"
                        "引用数字只能逐字引用记录。不猜测涨跌原因，不作投资建议。没有足够证据时明确说不能确定。"
                        + study
                    )
                result = model.create_chat_completion(
                    messages=messages,
                    max_tokens=420,
                    temperature=0.12,
                    repeat_penalty=1.04,
                    seed=91,
                )
                choice = result["choices"][0]
                text = choice["message"]["content"].strip()
                if choice.get("finish_reason") == "length":
                    text += "\n（回答达到本机长度上限，可追问“请继续”。）"
            label = "本机对话 · Qwen2.5 1.5B"
        else:
            return reply(
                "尚未连接对话模型",
                "请打开「API 设置」，按角色选择主 Agent，填入密钥并保存。要连续聊天，选择「本页连续启用」。",
                [],
                ["api"],
                "setup",
            )
        if not text:
            raise ValueError
        return reply(label, text, [], [], "chat")
    except Exception as exc:
        return reply(
            "对话未完成",
            str(exc)
            if isinstance(exc, model_api.ModelError)
            else "模型暂时无法回答，请重试或在 API 设置里更换模型。",
            [],
            ["api"],
            "error",
        )
