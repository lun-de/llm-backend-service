"""统一 Graph 编译和进程级实例缓存。"""

from threading import Lock
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from app.workflow.engine.registry import GraphRegistry


class GraphCompiler:
    """相同 Definition 只编译一次；编译图不持有某次执行的 State。"""

    def __init__(
        self, registry: GraphRegistry, *, checkpointer: BaseCheckpointSaver
    ) -> None:
        self.registry = registry
        self.checkpointer = checkpointer
        self._compiled: dict[tuple[str, str], CompiledStateGraph] = {}
        self._lock = Lock()

    def get(self, name: str, version: str | None = None) -> CompiledStateGraph:
        definition = self.registry.resolve(name, version)
        compiled = self._compiled.get(definition.key)
        if compiled is not None:
            return compiled
        with self._lock:
            compiled = self._compiled.get(definition.key)
            if compiled is None:
                graph = definition.builder()
                compiled = graph.compile(
                    checkpointer=self.checkpointer,
                    name=f"{definition.name}:{definition.version}",
                )
                self._compiled[definition.key] = compiled
        return compiled

    def compile_all(self) -> dict[tuple[str, str], CompiledStateGraph]:
        for definition in self.registry.list():
            self.get(*definition.key)
        return dict(self._compiled)

    @property
    def compiled_count(self) -> int:
        return len(self._compiled)
