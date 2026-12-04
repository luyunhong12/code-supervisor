"""验证 TOML/INI 原生语法及逐参数注释关联。"""

import pytest
from code_supervisor.parameter_docs import parameter_docs
from code_supervisor.structured_docs import ini_parameters, toml_parameters


@pytest.mark.parametrize(
    "source,paths,lines",
    [
        (
            "# 服务配置。\n[server]\n# 监听端口。\nport = 80\n",
            ["/server", "/server/port"],
            [2, 4],
        ),
        ('# 测量。\n"a.b" = 1\n# 值。\na.b = 2\n', ["/a.b", "/a/b"], [2, 4]),
        (
            '[[items]] # 商品。\nname="one" # 名称。\n[[items]] # 商品。\nname="two" # 名称。\n',
            ["/items/0", "/items/0/name", "/items/1", "/items/1/name"],
            [1, 2, 3, 4],
        ),
        (
            '# 文本。\ntext="""first\n# 不是参数注释\nlast"""\n# 次数。\ncount=1\n',
            ["/text", "/count"],
            [2, 6],
        ),
        ('# 引用名称。\n"a/b~c"=1\n', ["/a~1b~0c"], [2]),
    ],
)
def test_toml_paths_and_locations(source, paths, lines):
    """表、数组表、引号键和多行字符串使用真实语法路径。

    Args:
        source: TOML 文本。
        paths: 预期参数路径。
        lines: 预期声明行号。
    """
    rows = toml_parameters(source)
    assert [r["parameter"] for r in rows] == paths
    assert [r["line"] for r in rows] == lines
    assert all(r["description"].strip() for r in rows)


@pytest.mark.parametrize("source", ["a=1\na=2", '[x]\na="unterminated', "a={x=1,x=2}"])
def test_invalid_toml_rejected(source):
    """重复键和损坏语法不能进入文档通过结果。

    Args:
        source: 无效 TOML。
    """
    with pytest.raises(ValueError):
        toml_parameters(source)


def test_toml_inline_members_and_blank_line(tmp_path):
    """容器说明不覆盖内联成员，空行隔断注释关联。

    Args:
        tmp_path: 独立工程目录。
    """
    rows = toml_parameters("# 容器。\na={x=1, y=[{z=2}]}\n# 游离注释。\n\nb=1\n")
    assert [r["parameter"] for r in rows] == ["/a", "/a/x", "/a/y", "/a/y/0/z", "/b"]
    assert all(not r["description"].strip() for r in rows[1:])
    (tmp_path / "settings.toml").write_text("# 容器。\na={x=1}\n")
    (tmp_path / "docs.md").write_text("| /a/x | 实际数值。 |\n")
    out = tmp_path / "out"
    out.mkdir()
    result = parameter_docs(
        tmp_path,
        {},
        {"paths": ["settings.toml"], "documentation": {"settings.toml": "docs.md"}},
        out,
    )
    assert result["status"] == "pass"


def test_ini_defaults_multiline_and_native_comments():
    """默认值不被重复计数；续行和字面量井号不冒充独立参数。"""
    rows = ini_parameters(
        "; 默认配置。\n[DEFAULT]\nRetries=2 ; 重试上限。\n# 服务配置。\n[server]\n# 多行命令。\ncommand = first\n  second\nurl=https://host/#fragment ; 地址。\n"
    )
    assert [r["parameter"] for r in rows] == [
        "/DEFAULT",
        "/DEFAULT/retries",
        "/server",
        "/server/command",
        "/server/url",
    ]
    assert [r["line"] for r in rows] == [2, 3, 5, 7, 9]
    assert all(r["description"] for r in rows)


@pytest.mark.parametrize("source", ["key=1", "[x]\na=1\nA=2", "[x]\na=1\n[x]\nb=2"])
def test_ini_invalid_or_duplicate_rejected(source):
    """INI 缺节、重复节和大小写重复键必须拒绝。

    Args:
        source: 无效 INI 内容。
    """
    with pytest.raises(Exception):
        ini_parameters(source)


def test_ini_comment_text_and_blank_line_termination():
    """注释标记不进入说明正文，空行后缩进键是新参数。"""
    rows = ini_parameters("; 服务说明。\n[x]\na=first\n\n  b=second ; 第二项。\n")
    assert [(r["parameter"], r["description"]) for r in rows] == [
        ("/x", "服务说明。"),
        ("/x/a", ""),
        ("/x/b", "第二项。"),
    ]


def test_ini_blank_line_does_not_hide_duplicate_keys():
    """空行结束多行值后，缩进重复键仍按独立键拒绝。"""
    import configparser

    with pytest.raises(configparser.DuplicateOptionError):
        ini_parameters("[x]\na=first\n\n  b=second\n  b=third\n")
