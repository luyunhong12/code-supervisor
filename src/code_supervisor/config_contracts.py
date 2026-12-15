"""以显式规则验证 YAML、JSON 与 TOML 的标量和跨参数约束。"""

import json
import math
import operator
import tomllib

import yaml

from .checks import finding
from .config import inside
from .tasks import CheckError, save

TYPES = {
    "integer": (int,),
    "number": (int, float),
    "string": (str,),
    "boolean": (bool,),
}
OPERATORS = {"gt": operator.gt, "ge": operator.ge, "lt": operator.lt, "le": operator.le}


def number(value):
    """判断输入能否安全地作数值比较。

    Args:
        value: 待测配置项。
    """
    return type(value) is int or type(value) is float and math.isfinite(value)


def validate(options):
    """拒绝未知字段、无效路径和自相矛盾的边界。

    Args:
        options: 文件名及约束列表。
    """
    rules = options.get("rules")
    if (
        not isinstance(options.get("config"), str)
        or not options["config"].strip()
        or not isinstance(rules, list)
        or not rules
    ):
        raise ValueError("config-contracts 需要 config 和非空 rules")
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) - {
            "path",
            "type",
            "min",
            "max",
            "choices",
            *OPERATORS,
        }:
            raise ValueError("不支持的参数约束")
        for key in ("path", *OPERATORS):
            if key == "path" or key in rule:
                value = rule.get(key)
                if not isinstance(value, str) or not all(
                    part.strip() for part in value.split(".")
                ):
                    raise ValueError("约束路径必须为非空的点分键")
        kind = rule.get("type")
        if not isinstance(kind, str) or kind not in TYPES:
            raise ValueError("必须明确参数类型")
        if set(rule) & {"min", "max", *OPERATORS} and kind not in {"integer", "number"}:
            raise ValueError("仅数值支持范围和大小比较")
        for key in ("min", "max"):
            if key in rule and not number(rule[key]):
                raise ValueError("范围必须是有限数")
        if "min" in rule and "max" in rule and rule["min"] > rule["max"]:
            raise ValueError("参数下界大于上界")
        if "choices" in rule:
            choices = rule["choices"]
            if (
                not isinstance(choices, list)
                or not choices
                or any(
                    type(v) not in TYPES[kind] or type(v) is float and not number(v)
                    for v in choices
                )
            ):
                raise ValueError("choices 需要同类型的非空候选值列表")


def unique(pairs):
    """拒绝解析时的重复键。

    Args:
        pairs: 原始键值对。
    """
    data = {}
    for key, value in pairs:
        if key in data:
            raise CheckError(f"配置存在重复键 {key}")
        data[key] = value
    return data


class UniqueLoader(yaml.SafeLoader):
    """仅接收安全 YAML 标签并保留重复键错误。"""

    def construct_mapping(self, node, deep=False):
        """检查合并后的原始条目。

        Args:
            node: 当前映射。
            deep: 是否递归构造。
        """
        self.flatten_mapping(node)
        return unique(self.construct_pairs(node, deep=deep))


def get(data, path):
    """按点分路径读取配置。

    Args:
        data: 已解析的配置。
        path: 点分键。
    """
    for part in path.split("."):
        if not isinstance(data, dict) or part not in data:
            return None
        data = data[part]
    return data


def contracts(root, files, options, output):
    """核对必填标量，报告只记录键名与结果。

    Args:
        root: 项目根目录。
        files: 项目源码清单。
        options: 配置文件和规则。
        output: 独立证据目录。
    """
    validate(options)
    name = options["config"]
    path = inside(root, name)
    text = path.read_text()
    if path.suffix in {".yaml", ".yml"}:
        data = yaml.load(text, Loader=UniqueLoader)
    elif path.suffix == ".json":
        data = json.loads(text, object_pairs_hook=unique)
    elif path.suffix == ".toml":
        data = tomllib.loads(text)
    else:
        raise CheckError("仅支持 YAML、JSON 或 TOML 文件")
    issues = []
    evidence = []
    for rule in options["rules"]:
        key = rule["path"]
        value = get(data, key)
        problems = []
        if (
            type(value) not in TYPES[rule["type"]]
            or type(value) is float
            and not number(value)
        ):
            problems.append("必填项缺失、类型不符或数值非有限")
        else:
            if "choices" in rule and value not in rule["choices"]:
                problems.append("不在允许值中")
            if (
                "min" in rule
                and value < rule["min"]
                or "max" in rule
                and value > rule["max"]
            ):
                problems.append("超出允许范围")
            for op, compare in OPERATORS.items():
                if op in rule:
                    other = get(data, rule[op])
                    if not number(other) or not compare(value, other):
                        problems.append(f"不满足 {op} {rule[op]} 或对方缺少有效数值")
        evidence.append(dict(path=key, problems=problems))
        for problem in problems:
            issues.append(finding(name, 1, "CONFIG-CONSTRAINT", f"{key} {problem}"))
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        evidence=save(output, "constraints", evidence),
        scope="仅检查显式列出的必填标量与跨参数关系，不执行表达式",
    )
