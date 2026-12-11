from collections import defaultdict, deque
from collections.abc import Iterable


def topological_modules(
    modules: Iterable[str], dependencies: dict[str, tuple[str, ...]]
) -> tuple[str, ...]:
    nodes = tuple(dict.fromkeys(modules))
    known = set(nodes)
    unknown = {dep for values in dependencies.values() for dep in values} - known
    if unknown:
        raise ValueError(f"Unknown module dependencies: {sorted(unknown)}")
    indegree = {node: 0 for node in nodes}
    dependents: dict[str, list[str]] = defaultdict(list)
    for module, deps in dependencies.items():
        if module not in known:
            raise ValueError(f"Unknown module: {module}")
        for dependency in deps:
            indegree[module] += 1
            dependents[dependency].append(module)
    ready = deque(node for node in nodes if indegree[node] == 0)
    ordered: list[str] = []
    while ready:
        node = ready.popleft()
        ordered.append(node)
        for dependent in dependents[node]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
    if len(ordered) != len(nodes):
        raise ValueError("Module dependency cycle detected")
    return tuple(ordered)
