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


def test_lock_events(tmp_path):
    """验证锁环方向和每次持锁获取的位置，保留不完整告警。

    Args:
        tmp_path: 证据目录。
    """
    (issue,) = diagnostics(
        tmp_path,
        """WARNING: ThreadSanitizer: lock-order-inversion (potential deadlock)
  Cycle in lock order graph: M11 (0x10) => M12 (0x20) => M11
  Mutex M12 acquired here while holding mutex M11 in main thread:
    #0 lock lib.cpp:1
    #1 run src/b.cpp:12

  Mutex M11 acquired here while holding mutex M12 in thread T2:
    #0 run src/a.cpp:7

WARNING: ThreadSanitizer: lock-order-inversion
  Cycle in lock order graph: M2 => M4
""",
    )
    first, partial = issue["events"]
    assert first["cycle"] == ["M11", "M12", "M11"]
    assert first["acquisitions"] == [
        dict(held="M11", acquired="M12", file="src/b.cpp", line=12),
        dict(held="M12", acquired="M11", file="src/a.cpp", line=7),
    ]
    assert partial["cycle"] == [] and partial["acquisitions"] == []


def test_abnormal_events(tmp_path):
    """核对真实 CTest 的异常类别，不将普通失败或日志文本当成崩溃。

    Args:
        tmp_path: 证据目录。
    """
    suite = ET.Element("testsuite")
    for message in [
        "SEGFAULT",
        "Subprocess aborted",
        "NUMERICAL",
        "ILLEGAL",
        "Subprocess terminated",
        "Failed",
    ]:
        case = ET.SubElement(suite, "testcase", name=message)
        ET.SubElement(case, "failure", message=message)
        ET.SubElement(case, "system-out").text = "SEGFAULT"
    ET.ElementTree(suite).write(tmp_path / "sanitizer-tests.xml")
    issues = list(sanitizer_issues(tmp_path, []))
    assert len(issues) == 5
    assert all(
        issue["rule"] == "CTEST-ABNORMAL" and "Failed" not in issue["message"]
        for issue in issues
    )


def test_signal_events(tmp_path):
    """直接子进程信号和同值的普通退出码须分开处理。

    Args:
        tmp_path: 进程日志目录。
    """
    import os
    import signal
    from code_supervisor.process import execute

    if os.name == "posix":
        result = execute(
            ["{python}", "-c", "import os,signal;os.kill(os.getpid(),signal.SIGTERM)"],
            tmp_path,
            tmp_path / "term.log",
            finding_codes=(-signal.SIGTERM,),
        )
        assert result["status"] == "error" and result["signal"] == "SIGTERM"
    normal = execute(
        ["{python}", "-c", "raise SystemExit(143)"],
        tmp_path,
        tmp_path / "exit.log",
        finding_codes=(143,),
    )
    assert normal["status"] == "fail" and "signal" not in normal
