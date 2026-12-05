"""数据源抽象（仿照 Dify api/core/rag/datasource 的可插拔数据源）。
"""
from abc import ABC, abstractmethod
from pathlib import Path
from typing import override
import subprocess

from langchain_community.document_loaders import DirectoryLoader, TextLoader
from langchain_core.documents import Document

from app.utils.logger import app_logger


class DataSource(ABC):
    """数据源接口：任何知识来源都实现 load()，返回统一的 Document 列表。"""

    @abstractmethod
    def load(self) -> list[Document]:
        """加载并返回文档列表。"""
        raise NotImplementedError


class MarkdownDirectorySource(DataSource):
    """从目录递归加载 Markdown 文件（当前生产在用的源）。

    等价于原 DocumentManager.load_destination_documents 的行为，
    额外给每篇文档打上 source_type / category 元数据，便于后续过滤。
    """

    def __init__(self, base_dir: str | None = None, glob: str = "**/*.md"):
        if base_dir is None:
            # datasource.py -> rag -> app -> 项目根
            project_root = Path(__file__).parent.parent.parent
            base_dir = str(project_root / "data" / "documents" / "destinations")
        self.base_dir: Path = Path(base_dir)
        self.glob: str = glob

    @override
    def load(self) -> list[Document]:
        if not self.base_dir.exists():
            app_logger.warning(f"数据源目录不存在: {self.base_dir}")
            return []

        loader = DirectoryLoader(
            str(self.base_dir),
            glob=self.glob,
            loader_cls=TextLoader,
            # 显式 UTF-8 读取（避免中文 Windows GBK locale 下解码失败 / 依赖 chardet）
            loader_kwargs={"encoding": "utf-8", "autodetect_encoding": False},
        )
        documents = loader.load()
        app_logger.info(f"加载了 {len(documents)} 个文档（来源: {self.base_dir}）")

        for doc in documents:
            doc.metadata["source_type"] = "destination_guide"
            doc.metadata["category"] = "destinations"
        return documents


# GitHub Wiki 默认仓库地址（写死默认，免改 .env）。
# 每个仓库的 Wiki 对应一个隐藏 git 仓库：<repo>.wiki.git
DEFAULT_WIKI_REPO_URL = "https://github.com/0chu0/Triply-travel-planner.wiki.git"


class GitWikiSource(DataSource):
    """从 GitHub Wiki（git 仓库）加载 Markdown。

    - 首次：git clone 到本地缓存目录
    - 之后：git pull 更新（你在 wiki 新增/修改后，拉取 + 重建索引才生效）
    - wiki 为空 / 拉取失败：返回空列表并告警，不崩溃（RAG 优雅降级）
    """

    def __init__(self, repo_url: str | None = None, local_dir: str | None = None, glob: str = "**/*.md"):
        self.repo_url: str = repo_url or DEFAULT_WIKI_REPO_URL
        if local_dir is None:
            project_root = Path(__file__).parent.parent.parent
            local_dir = str(project_root / "data" / "documents" / "wiki")
        self.local_dir: Path = Path(local_dir)
        self.glob: str = glob

    def _sync(self) -> bool:
        """clone 或 pull wiki 仓库到本地缓存目录。返回是否成功。"""
        try:
            if (self.local_dir / ".git").exists():
                # 已有克隆：拉取更新
                _ = subprocess.run(
                    ["git", "-C", str(self.local_dir), "pull", "--ff-only"],
                    check=True, capture_output=True, text=True, timeout=60,
                )
                app_logger.info(f"🔄 Wiki 已更新: {self.local_dir}")
            else:
                # 首次：克隆（GitHub 在创建首个 Wiki 页后才存在 .wiki.git）
                self.local_dir.parent.mkdir(parents=True, exist_ok=True)
                _ = subprocess.run(
                    ["git", "clone", "--depth", "1", self.repo_url, str(self.local_dir)],
                    check=True, capture_output=True, text=True, timeout=120,
                )
                app_logger.info(f"📥 Wiki 已克隆: {self.repo_url} -> {self.local_dir}")
            return True
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as e:
            # 常见：wiki 尚未创建首个页面(.wiki.git 不存在)、无网络、无 git
            detail = getattr(e, "stderr", None) or str(e)
            app_logger.warning(f"⚠️ Wiki 同步失败（RAG 将无 wiki 数据）: {detail}")
            return False

    @override
    def load(self) -> list[Document]:
        synced = self._sync()
        if not synced:
            # git 不可用（容器未装 git）或网络失败（如云端连不上 GitHub）时，
            # 回退读取本地已有 wiki 目录（例如本地 clone 后 scp 上来的 md）。
            if not self.local_dir.exists():
                app_logger.warning(f"Wiki 同步失败且本地目录不存在: {self.local_dir}")
                return []
            app_logger.info(f"ℹ️ git 同步跳过/失败，回退读取本地 wiki 目录: {self.local_dir}")

        loader = DirectoryLoader(
            str(self.local_dir),
            glob=self.glob,
            loader_cls=TextLoader,
            loader_kwargs={"encoding": "utf-8", "autodetect_encoding": False},
        )
        documents = loader.load()
        app_logger.info(f"加载了 {len(documents)} 个 Wiki 文档（来源: {self.repo_url}）")

        for doc in documents:
            doc.metadata["source_type"] = "wiki"
            doc.metadata["category"] = "destinations"
        return documents