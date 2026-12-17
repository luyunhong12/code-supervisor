"""优先执行快速规则测试，减少变异失败后无必要的工具链运行。"""

import os
from pathlib import Path
from types import ModuleType


def references_target(module, target):
    """识别测试模块直接导入的目标模块和函数，未知时保持原调度。

    Args:
        module: 已收集的测试模块。
        target: 当前变异的模块限定名。
    """
    for value in vars(module).values():
        if isinstance(value, ModuleType) and value.__name__ == target:
            return True
        if callable(value) and getattr(value, "__module__", None) == target:
            return True
    return False


def pytest_collection_modifyitems(items):
    """仅调整执行顺序，保留全部已收集测试。

    Args:
        items: pytest 已收集的测试列表，原地稳定排序。
    """
    items.sort(key=integration_priority)
    name = os.environ.get("SUPERVISOR_MUTATION_FILE")
    if not name:
        return
    target = (
        Path(name.removeprefix("src/")).with_suffix("").as_posix().replace("/", ".")
    )
    matching_test = f"test_{Path(name).stem}.py"
    priorities = {}
    for item in items:
        if item.module not in priorities:
            priorities[item.module] = not references_target(item.module, target)

    def priority(item):
        """优先同名测试文件，再按直接引用排序，兼容 runpy 加载的脚本。

        Args:
            item: 当前测试项。
        """
        return item.path.name != matching_test, priorities[item.module]

    items.sort(key=priority)


def integration_priority(item):
    """将真实工具链集成测试放在规则测试之后。

    Args:
        item: pytest 测试项。
    """
    return item.path.name in {
        "test_remediation_tools.py",
        "test_typescript_docs.py",
        "test_frontend_docs.py",
        "test_frontend_quality.py",
        "test_architecture.py",
        "test_advanced.py",
        "test_supervisor.py",
        "test_native_usage.py",
        "test_required_scope_paths.py",
    }
