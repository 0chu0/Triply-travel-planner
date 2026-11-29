"""
启动脚本 - Windows 兼容版本（强制 SelectorEventLoop）
"""
import sys
import asyncio
import selectors

# 必须在导入任何其他模块之前设置！
if sys.platform == "win32":
    # 创建 selector
    selector = selectors.SelectSelector()
    # 创建基于 selector 的事件循环
    loop = asyncio.SelectorEventLoop(selector)
    # 设置为当前事件循环
    asyncio.set_event_loop(loop)
    # 设置策略（防止后续代码创建新的 ProactorEventLoop）
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import uvicorn

if __name__ == "__main__":
    # 关键：使用 uvicorn.Server 手动运行，而不是 uvicorn.run()
    config = uvicorn.Config(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=False,
        loop="none",  # 关键！告诉 uvicorn 不要创建新的事件循环
    )
    server = uvicorn.Server(config)

    if sys.platform == "win32":
        # 使用 Windows SelectorEventLoop 运行，兼容 stdio MCP 服务。
        loop = asyncio.get_event_loop()
        loop.run_until_complete(server.serve())
    else:
        # Python 3.13 不再保证主线程存在隐式事件循环。
        asyncio.run(server.serve())
