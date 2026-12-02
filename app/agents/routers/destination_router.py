"""
目的地 Router
Agent 自主决定是否调用 RAG 工具
"""
import json
from typing import TypedDict, Annotated, Literal
from operator import add
from pydantic import BaseModel, Field
from app.core.llm import build_chat_model
from langchain.agents import create_agent
from langgraph.graph import StateGraph, START, END
from langgraph.types import Send
from app.config import settings
from app.tools.rag_tools import get_rag_tools  # 导入 RAG 工具
from app.tools.mcp_tools import get_weather_tools  # 导入天气 MCP 工具
from app.utils.logger import app_logger


# ============== State 定义 ==============

class Classification(TypedDict):
    agent: Literal["explore", "weather"]
    query: str


class AgentOutput(TypedDict):
    agent_name: str
    result: str


class DestinationRouterState(TypedDict):
    original_query: str
    destination: str
    classifications: list[Classification]
    agent_results: Annotated[list[AgentOutput], add]
    final_report: str


# ============== 分类器（保持不变） ==============

class ClassificationResult(BaseModel):
    classifications: list[Classification] = Field(
        description="要调用的 Agent 列表及其子查询"
    )


def classifier_node(state: DestinationRouterState) -> dict:
    """分类器节点"""
    app_logger.info(f"分类器分析查询: {state['original_query']}")

    # 分类器是"选择题"（explore / weather 二选一或全选）→ light 档
    llm = build_chat_model("light")
    structured_llm = llm.with_structured_output(ClassificationResult)

    result = structured_llm.invoke([
        {
            "role": "system",
            "content": """你是旅行查询分类专家。分析用户查询，决定需要调用哪些 Agent：

**可用 Agent**：
- explore：景点攻略、美食推荐、住宿信息、交通指南（从知识库检索）
- weather：实时天气信息（调用天气 API）

**分类规则**：
1. 涉及景点、美食、住宿、攻略 → explore
2. 涉及天气、气温、降雨 → weather
3. 综合性查询（如"推荐XX旅游"）→ 两个都调用"""
        },
        {
            "role": "user",
            "content": f"目的地：{state['destination']}\n查询：{state['original_query']}"
        }
    ])

    app_logger.info(f"✅ 分类完成：{len(result.classifications)} 个 Agent")
    return {"classifications": result.classifications}


def route_to_agents(state: DestinationRouterState) -> list[Send]:
    """路由函数"""
    sends = []
    for classification in state["classifications"]:
        sends.append(
            Send(
                classification["agent"],
                {
                    "query": classification["query"],
                    "destination": state["destination"]
                }
            )
        )
    app_logger.info(f"并行发送 {len(sends)} 个任务")
    return sends


# ============== 探索 Agent（使用 RAG 工具） ==============

# 创建探索 Agent（带 RAG 工具）
def _create_explore_agent():
    """创建带 RAG 工具的探索 Agent"""

    # 探索 Agent = 从知识库检索并抽取攻略片段，属"抽取题" → light 档
    llm = build_chat_model("light", temperature=0.7)

    # 获取 RAG 工具
    rag_tools = get_rag_tools()

    # 创建 Agent - Agent 会自主决定调用哪些工具
    agent = create_agent(
        model=llm,
        tools=rag_tools,
        system_prompt="""你是一位专业的旅行顾问，负责为用户提供目的地的详细信息。

你有以下工具可以使用：
- search_destination_guide: 检索景点攻略、门票、游玩建议
- search_food_recommendations: 检索美食推荐
- search_accommodation_info: 检索住宿建议
- search_travel_tips: 检索旅行注意事项

**工作方式**：
1. 分析用户的查询需求
2. 根据需要选择合适的工具进行检索
3. 你可以调用多个工具来获取全面的信息
4. 基于检索到的信息，生成专业、详细的回答

**注意**：
- 只有当你需要知识库中的信息时才调用工具
- 如果用户只是闲聊或问简单问题，直接回答即可
- 整合多个工具的结果时，注意信息的逻辑性和连贯性
"""
    )

    return agent


# 全局 Agent 实例（避免重复创建）
_explore_agent = None


async def explore_agent_node(state: dict) -> dict:
    """
    探索 Agent 节点
    Agent 自主决定是否调用 RAG 工具
    """
    global _explore_agent

    query = state["query"]
    destination = state["destination"]

    app_logger.info(f"🏛️ 探索 Agent 执行: {destination} - {query}")

    # 懒加载 Agent
    if _explore_agent is None:
        _explore_agent = _create_explore_agent()

    # 构建用户消息
    user_message = f"请为我提供关于 {destination} 的以下信息：{query}"

    # 调用 Agent - Agent 会自主决定是否使用 RAG 工具
    response = await _explore_agent.ainvoke({
        "messages": [{"role": "user", "content": user_message}]
    })

    # 提取 Agent 的最终回复
    final_message = response["messages"][-1].content

    formatted_result = f"""## {destination} 旅游信息

{final_message}

---
*信息来源：知识库检索*
"""

    return {
        "agent_results": [
            {
                "agent_name": "explore",
                "result": formatted_result
            }
        ]
    }


# ============== 天气 Agent（调用高德天气 MCP） ==============

def _format_weather(destination: str, data: dict) -> str:
    """将高德天气 JSON 格式化为可读 Markdown"""
    city = data.get("city") or destination
    province = data.get("province", "")
    casts = data.get("casts", [])
    if not casts:
        return f"## {city} 天气信息\n\n（暂无预报数据）"
    header = f"## {city} 天气信息" + (f"（{province}）" if province else "")
    lines = [header, ""]
    for c in casts:
        date = c.get("date", "")
        day_w = c.get("dayweather", "")
        night_w = c.get("nightweather", "")
        day_t = c.get("daytemp", "")
        night_t = c.get("nighttemp", "")
        wind = c.get("daywind", "")
        lines.append(f"📅 {date}：{day_w} {day_t}°C / 夜间 {night_w} {night_t}°C，{wind}风")
    return "\n".join(lines)


def _coerce_weather_payload(raw) -> dict:
    """把天气工具返回值统一成 dict。

    MCP 适配层的 ainvoke 可能返回：
    - str：直接是 JSON 文本；
    - list：内容块列表（如 [TextContent(text=...)]），需取出其中的文本再解析；
    - dict：已解析好的对象。
    海外城市等场景下若返回 list，旧代码直接 data.get(...) 会抛
    'list' object has no attribute 'get'，这里统一兜底，避免整个天气节点失败。
    """
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"info": raw}
        except (ValueError, TypeError):
            return {"info": raw}
    if isinstance(raw, list):
        texts = []
        for item in raw:
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                texts.append(item["text"])
            else:
                text = getattr(item, "text", None)
                if isinstance(text, str):
                    texts.append(text)
        joined = "".join(texts).strip()
        if joined:
            try:
                parsed = json.loads(joined)
                if isinstance(parsed, dict):
                    return parsed
            except (ValueError, TypeError):
                pass
            return {"info": joined}
        # 空 list 或无法提取文本：当作无数据，交给上层友好提示
        return {"info": "天气服务未返回可解析的数据"}
    return {"info": str(raw)}


async def weather_agent_node(state: dict) -> dict:
    """
    天气 Agent：调用自建天气 MCP（高德天气 API）查询实时预报
    """
    destination = state["destination"]
    app_logger.info(f"🌤️ 天气 Agent 执行: {destination}")

    weather_tools = await get_weather_tools()
    if not weather_tools:
        result = f"## {destination} 天气信息\n\n⚠️ 天气服务暂不可用（未加载天气工具）"
    else:
        try:
            raw = await weather_tools[0].ainvoke({"city_adcode": destination})
            data = _coerce_weather_payload(raw)
            if data.get("error"):
                result = f"## {destination} 天气信息\n\n⚠️ {data['error']}"
            elif data.get("supported") is False:
                # 海外城市等不支持实时天气：如实转述，禁止编造
                info = data.get("info") or "该城市暂不在实时天气覆盖范围内"
                result = f"## {destination} 天气信息\n\n⚠️ {info}"
            else:
                result = _format_weather(destination, data)
        except Exception as e:
            app_logger.error(f"❌ 天气查询失败: {e}")
            result = f"## {destination} 天气信息\n\n⚠️ 天气查询失败：{e}"

    return {
        "agent_results": [
            {"agent_name": "weather", "result": result}
        ]
    }


# ============== 综合器 ==============

async def synthesizer_node(state: DestinationRouterState) -> dict:
    """综合 Agent 结果"""
    app_logger.info("综合 Agent 结果...")

    results = state["agent_results"]
    destination = state["destination"]

    if not results:
        return {"final_report": "未找到相关信息。"}

    sections = [r["result"] for r in results]
    source_text = "\n\n".join(sections)
    prompt = f"""你是目的地旅行信息综合器。请把下面来自攻略知识库和天气服务的资料整理成简洁、可执行的中文建议。
目的地：{destination}
要求：
1. 保留实时天气中的日期、最高/最低温和风力，不要改写或猜测数值。
2. 按‘适合人群、推荐体验、天气提醒、注意事项’组织内容。
3. 只使用资料中的事实。缺失信息写‘待确认’，不要编造价格、营业时间或交通数据。
4. 每个事实尽量保留来源段落，不要输出内部 Agent 名称。

资料：
{source_text}
"""
    try:
        llm = build_chat_model("main", temperature=0.2, streaming=False)
        response = await llm.ainvoke(prompt)
        final_report = response.content if isinstance(response.content, str) else str(response.content)
    except Exception as exc:
        app_logger.warning(f"目的地信息综合失败，回退为资料合并: {exc}")
        final_report = source_text

    app_logger.info("✅ 综合完成")
    return {"final_report": final_report}


# ============== 构建 Router 图 ==============

def create_destination_router():
    """创建目的地 Router"""

    workflow = StateGraph(DestinationRouterState)

    workflow.add_node("classifier", classifier_node)
    workflow.add_node("explore", explore_agent_node)
    workflow.add_node("weather", weather_agent_node)
    workflow.add_node("synthesizer", synthesizer_node)

    workflow.add_edge(START, "classifier")
    workflow.add_conditional_edges(
        "classifier",
        route_to_agents,
        ["explore", "weather"]
    )
    workflow.add_edge("explore", "synthesizer")
    workflow.add_edge("weather", "synthesizer")
    workflow.add_edge("synthesizer", END)

    app = workflow.compile()
    app_logger.info("✅ 目的地 Router 创建完成")

    return app
