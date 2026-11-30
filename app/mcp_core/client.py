"""
MCP 客户端管理器
统一管理所有 MCP 服务连接
"""
import asyncio
import os
import sys
from typing import Optional, List
from dotenv import load_dotenv
from langchain_mcp_adapters.client import MultiServerMCPClient
from app.utils.logger import app_logger
from app.config import settings

load_dotenv()


class MCPClientManager:
    """
    MCP 客户端管理器（单例模式）
    """

    _instance: Optional['MCPClientManager'] = None
    _client: Optional[MultiServerMCPClient] = None
    _tools: Optional[List] = None
    _server_tools: Optional[dict] = None  # 服务名 -> 该服务的工具列表（按能力聚合用）
    _lock = asyncio.Lock()

    # 项目根目录（用于 stdio 服务）
    PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../"))

    # 环境变量（追加 PYTHONPATH）
    ENV_VARS = os.environ.copy()
    ENV_VARS["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + ENV_VARS.get("PYTHONPATH", "")

    # 服务器配置
    # capability：声明该服务“能提供什么能力”，供 mcp_tools 按标签聚合工具，
    # 替代原先对工具名做子串匹配的脆弱写法（外部服务改工具名会静默失效）。
    SERVER_CONFIGS = {
        # ========== 自建服务（stdio） ==========
        "weather": {
            "command": sys.executable,
            "args": ["-m", "app.mcp_core.servers.weather_server"],
            "transport": "stdio",
            "env": ENV_VARS,
            "capability": ["weather"],
        },
        "search": {
            "command": sys.executable,
            "args": ["-m", "app.mcp_core.servers.search_server"],
            "transport": "stdio",
            "env": ENV_VARS,
            "capability": ["search"],
        },

        # ========== 外部服务（HTTP） ==========
        "amap": {
            "url": f"https://mcp.amap.com/mcp?key={os.getenv('AMAP_API_KEY', '')}",
            "transport": "http",
            "capability": ["map_poi"],  # 高德全量工具（POI/路线/天气）统一归为地图能力；不挂 weather 以免 15 个工具误并入天气步骤
        },
        "VariFlight-Aviation": {  # 新版飞常准 MCP，使用 Authorization Bearer 认证
            "url": settings.variflight_mcp_url,
            "transport": "streamable_http",
            "headers": {
                "Authorization": f"Bearer {os.getenv('VARIFLIGHT_API_KEY', '')}",
                "Content-Type": "application/json",
            },
            "capability": ["flight"],  # 日期能力已迁至本地工具，不再依赖本服务的 getTodayDate
        },
        "rollinggo-hotel-mcp": {
            "url": settings.rollinggo_hotel_mcp_url,
            "transport": "streamable_http",
            "headers": {
                "Authorization": f"Bearer {settings.rollinggo_hotel_mcp_api}",
                "Content-Type": "application/json",
            },
            "capability": ["hotel"],
        } if settings.rollinggo_hotel_mcp_api else None,
        "aigohotel-mcp": {
            "url": "https://mcp.aigohotel.com/mcp",
            "transport": "streamable_http",
            "headers": {
                "Authorization": f"Bearer {os.getenv('AIGOHOTEL_MCP_API')}",
                "Content-Type": "application/json"
            },
            "capability": ["hotel"],
        },
    }

    @classmethod
    async def get_instance(cls, servers: List[str] = None) -> 'MCPClientManager':
        """获取单例实例"""
        if cls._instance is None:
            async with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
                    await cls._instance.initialize(servers=servers)
        return cls._instance

    @classmethod
    def reset_instance(cls):
        """重置单例（用于测试）"""
        cls._instance = None

    async def initialize(self, servers: List[str] = None):
        """
        初始化 MCP 客户端

        Args:
            servers: 要启用的服务列表，默认启用所有
        """
        if self._client is not None:
            app_logger.warning("⚠️ MCP 客户端已初始化，跳过")
            return

        # 默认启用所有服务
        servers = servers or list(self.SERVER_CONFIGS.keys())
        raw_configs = {
            k: v for k, v in self.SERVER_CONFIGS.items()
            if k in servers and v is not None
        }

        # 剥离自定义元数据键（capability），只保留 langchain_mcp_adapters 认识的字段
        # （stdio: command/args/env/transport；http: url/transport/headers）。
        # 否则新版 adapter 会把 capability 当作会话参数转发给 _create_*_session()，
        # 报 unexpected keyword argument 'capability'，导致全部 MCP 服务加载失败。
        # capability 仍由 get_tools_by_capability() 从 SERVER_CONFIGS 读取，不影响聚合。
        configs = {
            name: {k: v for k, v in cfg.items() if k != "capability"}
            for name, cfg in raw_configs.items()
        }

        app_logger.info(f"初始化 MCP: {list(configs.keys())}")

        # 创建客户端
        self._client = MultiServerMCPClient(configs)

        # 逐服务加载工具：单点失败不影响其他服务
        # （langchain_mcp_adapters 的 get_tools() 内部用 TaskGroup/gather 且无 return_exceptions，
        #  任一服务失败会整体抛错，导致全部工具丢失；故改为逐个加载并容错）
        all_tools = []
        self._server_tools = {}  # 服务名 -> 该服务的工具列表（供按能力聚合用）
        primary_hotel_loaded = False
        for name in configs:
            capabilities = raw_configs.get(name, {}).get("capability", [])
            # Avoid exposing duplicate searchHotels/getHotelDetail tool names.
            # RollingGo is primary when configured. AIGOHOTEL is loaded only
            # when RollingGo is unavailable or not configured.
            if name == "aigohotel-mcp" and primary_hotel_loaded:
                app_logger.info("⏭️ RollingGo 酒店 MCP 已加载，跳过 AIGOHOTEL 备用工具以避免重名")
                continue
            try:
                tools = await self._client.get_tools(server_name=name)
                self._server_tools[name] = tools
                all_tools.extend(tools)
                if name == "rollinggo-hotel-mcp" and "hotel" in capabilities:
                    primary_hotel_loaded = True
                app_logger.info(f"✅ {name}: 加载 {len(tools)} 个工具")
            except Exception as e:
                app_logger.warning(f"⚠️ 服务 {name} 加载失败（已跳过）: {e}")
        self._tools = all_tools
        app_logger.info(f"✅ 共加载 {len(self._tools)} 个 MCP 工具（来自 {len(configs)} 个服务）")

    async def close(self):
        """关闭客户端"""
        if self._client:
            self._client = None
            self._tools = None
            app_logger.info("MCP 客户端已关闭")

    #充当对外接口(懒加载策略)
    async def get_tools(self) -> List:
        """
        获取所有 MCP 工具

        Returns:
            LangChain 工具列表
        """
        if self._client is None:
            raise RuntimeError("MCP 客户端未初始化，请先调用 initialize()")

        # 如果已缓存，直接返回（None 表示尚未加载，空列表表示已加载但无工具）
        if self._tools is not None:
            return self._tools

        # 否则重新获取
        self._tools = await self._client.get_tools()
        return self._tools

    def get_tools_by_capability(self, capability: str) -> List:
        """
        按能力标签聚合 MCP 工具（基于已加载的 per-server 缓存，O(1) 标签匹配）。

        替代原先对工具名做子串匹配的写法：外部服务即便改名/换供应商，
        只要 SERVER_CONFIGS 里该服务的 capability 标签不变，工具就能被正确聚合，不会静默失效。

        Args:
            capability: 能力标签，如 "weather" / "hotel" / "search" / "map_poi" / "flight"
        Returns:
            LangChain 工具列表（来自所有声明了该能力的服务）
        """
        if self._server_tools is None:
            return []
        result = []
        for name, tools in self._server_tools.items():
            caps = self.SERVER_CONFIGS.get(name, {}).get("capability", [])
            if capability in caps:
                result.extend(tools)
        return result


async def get_mcp_client(servers: List[str] = None) -> MCPClientManager:
    """获取 MCP 客户端管理器实例"""
    return await MCPClientManager.get_instance(servers)
