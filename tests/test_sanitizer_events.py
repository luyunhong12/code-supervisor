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


def test_race_events(tmp_path):
    """冲突两端分别归因，不把线程创建栈当成访问位置。

    Args:
        tmp_path: 证据目录。
    """
    (issue,) = diagnostics(
        tmp_path,
        """WARNING: ThreadSanitizer: data race (pid=1)
  Atomic write of size 8 at 0x1 by thread T2:
    #0 store src/b.cpp:12

  Previous read of size 8 at 0x1 by main thread:
    #0 load src/a.cpp:7

SUMMARY: ThreadSanitizer: data race
WARNING: ThreadSanitizer: data race (pid=2)
  Read of size 4 at 0x2 by thread T1:
    #0 missing

  Thread T1 created at:
    #0 spawn src/a.cpp:31""",
    )
    first, second = issue["events"]
    current, previous = first["accesses"]
    assert current == dict(
        previous=False,
        atomic=True,
        access="write",
        size=8,
        thread="thread T2",
        file="src/b.cpp",
        line=12,
    )
    assert previous == dict(
        previous=True,
        atomic=False,
        access="read",
        size=8,
        thread="main thread",
        file="src/a.cpp",
        line=7,
    )
    assert "file" not in second and "file" not in second["accesses"][0]
