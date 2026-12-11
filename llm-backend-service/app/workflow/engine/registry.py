"""进程级 Workflow Definition Registry。"""

from app.workflow.engine.definition import WorkflowDefinition


class WorkflowAlreadyRegisteredError(ValueError):
    pass


class WorkflowNotRegisteredError(LookupError):
    pass


class GraphRegistry:
    """启动阶段写入、运行阶段只读的版本化注册表。"""

    def __init__(self) -> None:
        self._definitions: dict[tuple[str, str], WorkflowDefinition] = {}
        self._defaults: dict[str, str] = {}
        self._frozen = False

    def register(
        self, definition: WorkflowDefinition, *, default: bool = False
    ) -> WorkflowDefinition:
        if self._frozen:
            raise RuntimeError("workflow registry is frozen")
        if definition.key in self._definitions:
            raise WorkflowAlreadyRegisteredError(
                f"Workflow is already registered: {definition.name}:{definition.version}"
            )
        if default and definition.name in self._defaults:
            raise WorkflowAlreadyRegisteredError(
                f"Workflow default version already exists: {definition.name}"
            )
        self._definitions[definition.key] = definition
        if default:
            self._defaults[definition.name] = definition.version
        return definition

    def freeze(self) -> None:
        if not self._definitions:
            raise RuntimeError("cannot freeze an empty workflow registry")
        self._frozen = True

    def resolve(self, name: str, version: str | None = None) -> WorkflowDefinition:
        resolved_version = version or self._defaults.get(name)
        if resolved_version is None:
            versions = [key[1] for key in self._definitions if key[0] == name]
            if len(versions) == 1:
                resolved_version = versions[0]
        if resolved_version is None:
            raise WorkflowNotRegisteredError(
                f"Workflow version is required or no default exists: {name}"
            )
        try:
            return self._definitions[(name, resolved_version)]
        except KeyError as exc:
            raise WorkflowNotRegisteredError(
                f"Workflow is not registered: {name}:{resolved_version}"
            ) from exc

    def list(self) -> tuple[WorkflowDefinition, ...]:
        return tuple(
            self._definitions[key]
            for key in sorted(self._definitions, key=lambda item: (item[0], item[1]))
        )
