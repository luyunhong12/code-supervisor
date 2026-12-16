"""运行时事件证据解析回归。"""

from xml.etree import ElementTree as ET

from code_supervisor.native import sanitizer_issues


def diagnostics(root, text):
    """写入用例日志并按实际检查路径解析。

    Args:
        root: 测试目录。
        text: 用例输出。
    """
    suite = ET.Element("testsuite")
    case = ET.SubElement(suite, "testcase", name="sample")
    ET.SubElement(case, "system-out").text = text
    ET.ElementTree(suite).write(root / "sanitizer-tests.xml")
    return list(sanitizer_issues(root, [], ["src/a.cpp", "src/b.cpp"]))


def test_lifetime_events(tmp_path):
    """访问、释放和分配位置必须分别归因。

    Args:
        tmp_path: 日志目录。
    """
    (issue,) = diagnostics(
        tmp_path,
        """ERROR: AddressSanitizer: heap-use-after-free on address
 #0 read /tmp/src/a.cpp:15:7
freed by thread T0 here:
 #0 lib.cpp:99
 #1 src/b.cpp:4
previously allocated by thread T0 here:
 #1 src/b.cpp:2
SUMMARY: AddressSanitizer: heap-use-after-free""",
    )
    assert (issue["file"], issue["line"]) == ("src/a.cpp", 15)
    (event,) = issue["events"]
    assert event["released_at"] == dict(file="src/b.cpp", line=4)
    assert event["allocated_at"] == dict(file="src/b.cpp", line=2)


def test_null_events(tmp_path):
    """未知位置不能猜测，保留多个空指针事件。

    Args:
        tmp_path: 日志目录。
    """
    (issue,) = diagnostics(
        tmp_path,
        "src/a.cpp:18:9: runtime error: load of null pointer\nnot_src/a.cpp:7: runtime error: member access within null pointer",
    )
    assert issue["events"] == [
        dict(kind="null-pointer", file="src/a.cpp", line=18),
        dict(kind="null-pointer"),
    ]
