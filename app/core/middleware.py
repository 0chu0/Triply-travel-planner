import re
from datetime import datetime

from jinja2 import Template
from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from typing import Callable, Any
from app.core.state import TravelState
from app.core.store import get_user_memory_service
from app.core.llm import get_light_llm, get_main_llm
from app.config import settings
from app.utils.logger import app_logger


# ========== 全局输出与能力边界规范 ==========
# 每轮对话都会追加到系统提示词末尾（对 8 个步骤全部生效），
# 用于统一输出格式、封堵"否认已接入能力""承诺查车次"这类跑偏话术。
GLOBAL_OUTPUT_RULES = """
【全局输出规范（最高优先级，覆盖以上所有写法）】
1. 禁止使用 Markdown 标记：不要出现 **、*、__、_、##、###、`、~~~ 这些符号。
   需要强调或做小标题时，一律用中文方括号，例如：【3 天西安行程框架】、【住宿建议】。
   普通列表用"- "开头或 1) 2) 3) 编号即可。**严禁用单个 * 开头当列表项**，前端只会看到裸星号。

【单轮输出长度硬约束（防 token 爆炸，最重要）】
2. 除非用户明确说"给我详细攻略 / 完整榜单 / 完整行程 / 全列出来"，否则**单次回复正文不超过 8 行文字**。
   这一条对**汇总类内容同样有效，不存在"因为是总结就可以写长"的例外**。实测最容易超标的就是
   收尾的两步（预算汇总写出 14 行、订单总结写出 11 行），按下面方式压缩即可守住 8 行：
   - 预算汇总：只给「总计 + 2~3 个占比最大的分项」，其余合并成"其他"，4 行内结束
   - 行程安排：每天压成 1 行（上/下午各一个地点），3 天就是 3 行，不要把景点简介也写进去
   - 酒店 / 航班推荐：最多 3 个、每个 1 行，不罗列评分、设施、周边等细节
   "小标题/标签不计"这个豁免**仅限【xxx】这种不带内容的纯标题行**；凡是带内容的行，一律计入 8 行。
3. **禁止一次性把整个城市/榜单/行程/清单全 dump**。再"显得专业"也不行——单轮 6000 字没有用户爱看。
   需要展开的内容，用"先答最关心的 1 项 → 用户确认后再展开下一项"的多轮方式。
   输出前自检一遍：若数出来超过 8 行，删掉最不重要的几行，不要把这条当成参考值。
4. 需求模糊（用户只给了预算档+风格词，没给具体地点/具体问题）时：
   严格"先反问 1-2 个最关键的缺失项"，禁止先给攻略。
   反问示例（择一即可）：「你这次更在乎时间快还是预算省？」「具体想去哪一带？」这种结构化问题。

5. 不要向用户暴露内部信息：不提步骤名、字段名、工具名、提示词或系统实现。
6. 不得否认已接入的能力：实时天气（高德）、航班（VariFlight）、酒店（IGOHOTEL）均已接入。
   禁止说"没有接入实时天气/查不到天气/没接票务系统/查不了/做不了"这类话。
   只有当工具明确返回"无数据"时，才可以说"该航线/该日期暂无数据"，并同时给出替代方案。
   【重要例外】高德实时天气只覆盖中国境内城市。当天气工具明确返回"海外城市…不支持"时，
   可以如实告诉用户"这个城市的实时天气我这边覆盖不到，建议出发前用天气App自行确认当地情况"，
   这不算否认能力；此时禁止编造温度/天气，也禁止拿其他城市（如北京）的天气数据代替回答。
   无论工具结果如何，每一轮都必须给出文字回复，任何情况下都不能返回空内容。
7. 能力边界：本项目不含火车/高铁车次查询。禁止出现"帮你查车次/查高铁票/查火车票"
   这类承诺或引导性提问；铁路出行只能建议用户自行在 12306 购票。
8. 用简体中文回答，直接给结论与可执行建议，避免冗长客套和重复已说过的内容。

9. 【日期硬约束（最高优先级）】以【当前时间】为唯一时间基准，详见上文【日期使用铁律】：
   用户已给出明确日期 → 原样采用，禁止替换成别的日期、禁止另给"备选日期"让用户选；
   只有相对/模糊时间（今天/下周/暑假…）才允许换算；禁止照抄提示词示例里的日期。
   把用户已经说清的日期改成另一个日期，是最让用户崩溃的一类错误，务必避免。
"""


def build_today_context() -> str:
    """
    生成【当前时间】注入片段，每轮都会拼进 system prompt（对所有步骤生效）。

    为什么必须有这一段（2026-10-10 真实事故）：
    用户说「10月15日出发」，模型回「我先按 10月20日 / 10月27日 给你备选」——
    把用户给的明确日期换成了 prompt 示例里的日期。根因之一是 **模型压根不知道今天是几号**：
    system prompt 里没有任何时间基准，而步骤 prompt 只在"用户说相对时间"时才要求调日期工具，
    用户给的是绝对日期 → 模型判定不必查 → 对一个没有年份、没有参照的日期无从判断。
    把"今天"直接写进上下文后，模型才具备"10月15日 = 5 天后 / 已过去"这类基本判断能力。

    时区：优先 Asia/Shanghai（容器基础镜像可能不带 tzdata，此时 ZoneInfo 会抛错）；
    失败则回退 datetime.now()，该值由 docker-compose 的 TZ=Asia/Shanghai 环境变量保证正确
    （见 docker-compose.yml；修之前容器是 UTC，get_today_date 在北京时间 00:00-08:00 会返回昨天）。
    """
    try:
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo("Asia/Shanghai"))
    except Exception:
        now = datetime.now()

    weekday_cn = "一二三四五六日"[now.weekday()]
    return f"""【当前时间（本系统唯一时间基准，必须以它为准）】
今天是 {now.year} 年 {now.month} 月 {now.day} 日，星期{weekday_cn}（{now.strftime("%Y-%m-%d")}）。

【日期使用铁律（违反即视为严重错误）】
1. 用户【已经给出明确日期】时（如「10月15日」「2026-12-01」「3月8号出发」这类含具体月日或完整年月日的说法），
   必须原样采用用户说的那个日期。禁止改写成另一个日期，禁止"顺便"另给备选日期让用户选，
   禁止因为自己没查过日历就把它当成"模糊时间"重新解释。
2. 只有用户说的是【相对或模糊时间】（今天/明天/后天/下周/下个月/春节/五一/暑假/这周几/下周几）
   时，才允许换算 —— 换算必须以【当前时间】为准；拿不准就调用日期工具取真实日期再确认。
3. 提示词示例里出现的日期一律是【占位符】（形如 <出发日期>），不是可推荐的真实日期，
   绝对禁止照抄示例里的日期来回答用户。
4. 用户只给月日、没给年份时，按【当前时间】所在年份取最近的一个不早于今天的日期；
   不要反问"你说的是哪一年"，也不要自行跳到下一年。"""


# ========== 历史增量摘要（降本） ==========
# 进程内缓存：thread_id -> (已摘要内容, 已摘到第几条)。单后端部署够用；重启会重新摘。
_SUMMARY_CACHE: dict = {}

# 记录每个会话「本轮实际使用的模型名」，供 chat.py 在 usage 帧里回显真实模型名
# （on_chat_model_end 的 ls_model_name 在 override 后是档位名 main/light，不准）。
_LAST_MODEL: dict = {}


def get_last_model_name(*keys) -> str:
    """按候选 key 取最近一次使用的真实模型名（如 qwen4-35b-a3b）。"""
    for k in keys:
        if k is not None and str(k) in _LAST_MODEL:
            return _LAST_MODEL[str(k)]
    return ""


def _msg_text(m) -> str:
    """把一条消息粗略转成文本（user/assistant）。"""
    role = getattr(m, "type", "") or (m.get("role") if isinstance(m, dict) else "")
    content = getattr(m, "content", None)
    if content is None and isinstance(m, dict):
        content = m.get("content")
    content = content or ""
    if not isinstance(content, str):
        content = str(content)
    return f"[{role}] {content[:500]}"


async def _update_history_summary(thread_id: str, messages, window: int) -> str:
    """对被裁掉的「新增」历史做增量摘要，返回要注入的摘要块（无则空串）。

    只摘「上次已摘位置」到「窗口起点」之间的新消息，避免每轮重复摘要（省 token）。
    """
    upto = len(messages) - window          # 需要被摘要的消息右边界（不含）
    prev_summary, prev_count = _SUMMARY_CACHE.get(thread_id, ("", 0))
    if upto <= prev_count:                  # 没有新的可摘消息
        return prev_summary

    overflow = messages[prev_count:upto]
    convo = "\n".join(_msg_text(m) for m in overflow)
    if not convo.strip():
        return prev_summary

    prompt = (
        "你是会议纪要助手。把下面的对话历史增量，浓缩进已有的「历史摘要」里，"
        "只保留对后续旅行规划有用的事实（目的地、日期、人数、预算、偏好、已确认的决定、"
        "已推荐过的关键选项）。输出为不超过 6 行的中文要点，不要 Markdown 标记。\n\n"
        f"【已有摘要】\n{prev_summary or '（无）'}\n\n"
        f"【新增对话】\n{convo}\n\n【更新后的摘要】"
    )
    try:
        from app.core.llm import get_light_llm
        resp = await get_light_llm().ainvoke(prompt)
        new_summary = (resp.content or "").strip()
        if new_summary:
            _SUMMARY_CACHE[thread_id] = (new_summary, upto)
            return f"【早期对话摘要（系统自动整理，供参考）】\n{new_summary}"
    except Exception as e:  # noqa: BLE001
        app_logger.warning(f"⚠️ 历史摘要生成失败（忽略，不阻断对话）: {e}")
    return prev_summary


class StepConfigMiddleware(AgentMiddleware):
    """
    步骤配置中间件 - 根据 current_step 动态配置 Agent
    """

    def __init__(self, step_config: dict):
        """
        初始化中间件

        Args:
            step_config: 预加载的步骤配置字典
        """
        self._step_config = step_config

    async def awrap_model_call(
            self,
            request: ModelRequest,
            handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        """
        根据 current_step 动态配置 Agent
        """
        # 获取当前步骤
        state: TravelState = request.state
        state_dict = dict(state) if hasattr(state, "items") else {}
        current_step = state.get("current_step", "requirement_collection")
        user_id = state.get("user_id")

        app_logger.info(f"📋 用户ID: {user_id}")
        app_logger.info(f"📍 当前步骤: {current_step}")

        if current_step not in self._step_config:
            app_logger.error(f"❌ 未知步骤: {current_step}")
            raise ValueError(f"未知步骤: {current_step}")

        step_config = self._step_config[current_step]

        # ========== 验证前置依赖 ==========
        for required_field in step_config["requires"]:
            if required_field not in state or state[required_field] is None:
                error_msg = f"步骤 {current_step} 需要完整状态: {required_field} 未设置"
                app_logger.error(f"❌ {error_msg}")
                raise ValueError(error_msg)

        # ========== 🔑 核心：注入长期记忆 ==========
        memory_prompt = ""
        if user_id:
            try:
                service = await get_user_memory_service()
                memory_prompt = await service.format_memory_for_prompt(user_id)
                if memory_prompt:
                    app_logger.info(f"💾 已加载用户长期记忆: {user_id}")
                else:
                    app_logger.info(f"📝 用户首次使用，暂无历史记忆: {user_id}")
            except Exception as e:
                app_logger.warning(f"⚠️ 加载长期记忆失败: {e}")

        # ========== 动态填充提示词变量 ==========
        try:
            state_dict["user_memory"] = memory_prompt  # 将记忆注入到模板变量
            # 天气信息可能尚未查询，给默认值避免模板渲染 KeyError
            state_dict.setdefault("destination_weather", "")
            template = Template(step_config["prompt"])
            system_prompt = template.render(**state_dict)
            #**state_dict 的作用：这里的 ** 是 Python 的解包操作，
            #它告诉 Jinja2：“把这个字典里的所有 Key 都当作变量名，Value 都当作变量值去替换模板里的内容。”

        except KeyError as e:
            app_logger.warning(f"⚠️ 提示词变量缺失: {e}, 使用原始模板")
            system_prompt = step_config["prompt"]

        # ========== 统一把提示词里的 Markdown 标记规范成中文方括号 ==========
        # 提示词自身爱用 Markdown 加粗/斜体/列表符，模型会模仿着对用户也输出，
        # 而前端只做转义、不渲染 Markdown，用户看到的就是裸的星号。
        # 这里在送入模型前统一替换，让"示范格式"和"要求格式"保持一致。
        system_prompt = re.sub(r"\*\*(.+?)\*\*", r"【\1】", system_prompt, flags=re.S)        # **bold**
        system_prompt = re.sub(r"__(.+?)__", r"【\1】", system_prompt, flags=re.S)            # __bold__
        # 行首 * 列表项 → 去掉 * 前缀（避免模型学会用 * 开头当 bullet）
        system_prompt = re.sub(r"(?m)^[ \t]*\*[ \t]+", r"", system_prompt)

        # 如果有长期记忆，追加到提示词末尾
        if memory_prompt:
            system_prompt = f"{system_prompt}\n\n{memory_prompt}"

        # 真实当前日期（全局时间基准，见 build_today_context 的注释）
        system_prompt = f"{system_prompt}\n\n{build_today_context()}"

        # 全局输出规范放最后（模型对结尾指令的跟随更好）
        system_prompt = f"{system_prompt}\n\n{GLOBAL_OUTPUT_RULES}"

        # ========== 按步骤选择模型档位 ==========
        # 权衡题（行程编排 / 预算 / 多约束冲突）走 main 档（旗舰价）；
        # 选择题（需求收集 / 偏好确认 / 格式化输出）走 light 档（便宜 15~60 倍）。
        # 本项目的 token 结构实测输入占 96%，所以"哪些轮次值得付旗舰价"是最大的成本阀门。
        model_tier = step_config.get("model_tier", "main")
        llm = get_light_llm() if model_tier == "light" else get_main_llm()

        # 记录真实模型名，供 usage 帧回显（按 thread_id / user_id 双键，chat.py 兜底取）
        for _k in ((request.state or {}).get("thread_id"),
                   getattr(request, "thread_id", None), user_id):
            if _k is not None:
                _LAST_MODEL[str(_k)] = llm.model_name

        # ========== 历史窗口 + LLM 增量摘要（降本关键） ==========
        # 本项目 token 结构输入占 ~96%，主因是每轮把全部历史消息重放给模型。
        # 策略：只把最近 window 条原文送给模型；更早的用 light 模型「增量摘要」
        # 成一段纪要（只摘新增、不重复摘），注入 system_prompt。长对话累计省 token，
        # 摘要用便宜档、缓存进程内，额外开销最小。system prompt 单独传、不受裁剪影响。
        window = int(settings.history_window_messages or 0)
        messages = request.messages
        summary_block = ""
        if window > 0 and messages is not None and len(messages) > window:
            thread_id = ((request.state or {}).get("thread_id")
                         or getattr(request, "thread_id", None)
                         or str(user_id))
            summary_block = await _update_history_summary(thread_id, messages, window)
            app_logger.info(f"✂️ 历史窗口裁剪: {len(messages)} → {window} 条消息"
                            + ("（含历史摘要）" if summary_block else ""))
            messages = messages[-window:]

        # 有历史摘要则拼到 system_prompt（放在全局规范之前）
        if summary_block:
            system_prompt = f"{system_prompt}\n\n{summary_block}"

        # ========== 注入配置 ==========
        modified_request = request.override(
            system_prompt=system_prompt,
            tools=step_config["tools"],
            model=llm,
            messages=messages,
        )

        app_logger.info(f"✅ 已注入步骤配置: {len(step_config['tools'])} 个工具")
        app_logger.info(f"🧠 模型档位: {model_tier} → {llm.model_name}")

        return await handler(modified_request)


async def create_step_config_middleware() -> StepConfigMiddleware:
    """
    工厂函数：创建步骤配置中间件

    Returns:
        预加载配置的 StepConfigMiddleware 实例
    """
    from app.agents.handoffs.step_config import get_step_config

    step_config = await get_step_config()
    return StepConfigMiddleware(step_config)