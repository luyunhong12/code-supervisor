"""跨文件回调、共享字段、资源清理和风险清单回归测试。"""

import json

import pytest

from code_supervisor.adapters import advanced_checks, validate_settings
from code_supervisor.cli import write_report
from code_supervisor.inventory import completeness


def review(root, sources, name="ros2-callbacks", **options):
    """写入测试工程并仅执行静态检查。

    Args:
        root: 临时项目路径。
        sources: 文件名和内容。
        name: 检查器。
        options: 检查设置。
    """
    files = {}
    for path, body in sources.items():
        (root / path).parent.mkdir(exist_ok=True, parents=True)
        (root / path).write_text(body)
        files[path] = "python" if path.endswith(".py") else "cpp"
    cfg = dict(checks=[name], settings={name: options})
    validate_settings(cfg["settings"])
    return advanced_checks(root, cfg, files, root, "full", False)[0]


@pytest.mark.parametrize(
    "source",
    [
        "import pkg.work as w\nnode.create_timer(1,w.tick)",
        "from .work import tick as cb\nnode.create_timer(1,cb)",
    ],
)
def test_imports_and_recursion(tmp_path, source):
    """跟踪导入别名和递归，核对诊断位于实际等待点。

    Args:
        tmp_path: 临时目录。
        source: 入口源码。
    """
    row = review(
        tmp_path,
        {
            "pkg/main.py": source,
            "pkg/work.py": "from time import sleep as delay\ndef tick(): helper()\ndef helper():\n tick()\n delay(1)",
            "other/work.py": "def tick(): pass",
        },
    )
    assert row["status"] == "fail", row
    (issue,) = row["findings"]
    assert issue["file"] == "pkg/work.py" and issue["line"] == 5
    assert [item["target"] for item in issue["call_chain"]] == ["helper", "time.sleep"]


def test_scopes(tmp_path):
    """不同类的同名方法和未调用嵌套定义互不影响。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {"node.py": """class A:
 def start(self): self.create_timer(1,self.tick)
 def tick(self): self.run()
 def run(self):
  def nested(): time.sleep(1)
class B:
 def tick(self): time.sleep(1)
 def run(self): time.sleep(1)
"""},
    )
    assert row["status"] == "pass", row


@pytest.mark.parametrize("callback", ["[]{ process(); }", "process"])
def test_cpp(tmp_path, callback):
    """C++ 跨文件查找限定名称，避免命中其他命名空间。

    Args:
        tmp_path: 临时目录。
        callback: 注册的表达式。
    """
    row = review(
        tmp_path,
        {
            "main.cpp": f"namespace app {{ void start(){{ create_wall_timer(period,{callback}); }} }}",
            "work.cpp": "namespace app { void process(){ helper(); } void helper(){ std::this_thread::sleep_for(d); } }",
            "other.cpp": "namespace other { void process(){ foo.wait(); } }",
        },
    )
    assert row["status"] == "fail", row
    (issue,) = row["findings"]
    assert (
        issue["file"] == "work.cpp"
        and issue["call_chain"][-1]["target"] == "std::this_thread::sleep_for"
    )


def test_ambiguous(tmp_path):
    """重复定义不能随意选择一个回调入口。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {
            "main.cpp": "void start(){create_wall_timer(period,tick);}",
            "a.cpp": "void tick(){}",
            "b.cpp": "void tick(int a){f.wait();}",
        },
    )
    assert row["status"] == "error" and row["exceptions"]


@pytest.mark.parametrize("guard,expected", [("self.lock", 0), ("self.other", 1)])
def test_shared(tmp_path, guard, expected):
    """跨 helper 传递保护锁，发现未共享相同保护锁的读写。

    Args:
        tmp_path: 临时目录。
        guard: 读取端保护锁。
        expected: 需要复核的字段数。
    """
    row = review(
        tmp_path,
        {"node.py": f"""class Node:
 def start(self):
  self.create_timer(1,self.tick)
  self.create_subscription(T,'x',self.read,1)
 def tick(self):
  with self.lock: self.update()
 def update(self): self.count += 1
 def read(self,msg):
  with {guard}: print(self.count)
"""},
        guard_locks=["self.lock", "self.other"],
    )
    assert row["status"] == "pass"
    assert [item["rule"] for item in row["exceptions"]] == ["ROS-SHARED"] * expected


@pytest.mark.parametrize(
    "body,rules",
    [
        ("with open(p) as f: read(f)", []),
        ("f=open(p)\ntry: read(f)\nfinally: f.close()", []),
        ("f=open(p)\nread(f)\nf.close()", ["PY-CLEANUP"]),
        ("f=open(p)\nif done: return\nf.close()", ["PY-CLEANUP"]),
        ("f=open(p)\nreturn f", []),
        ("f=open(p)\ntry: read(f)\nfinally: pass; f.close()", []),
        ("f=open(p)\ntry: read(f)\nfinally: log(); f.close()", ["PY-CLEANUP"]),
        ("f=open(p)\nf.close(read())", ["PY-CLEANUP"]),
        ("f=open(p)\nf.close(force=True)", ["PY-CLEANUP"]),
        ("try: read()\nexcept (ValueError, Exception): pass", ["PY-SILENT-EXCEPT"]),
        (
            "try: read()\nexcept (ValueError, (builtins.BaseException,)): ...",
            ["PY-SILENT-EXCEPT"],
        ),
        ("try: read()\nexcept builtins.Exception: pass", ["PY-SILENT-EXCEPT"]),
        ("try: read()\nexcept (ValueError, OSError): pass", []),
        ("try: read()\nexcept (ValueError, Exception): raise", []),
        ("try: read()\nexcept service.Exception: pass", []),
        ("try: read()\nexcept Exception: pass", ["PY-SILENT-EXCEPT"]),
        ("try: read()\nexcept: ...", ["PY-SILENT-EXCEPT"]),
        ("try: read()\nexcept ValueError: pass", []),
        ("try: read()\nexcept Exception: raise", []),
    ],
)
def test_cleanup(tmp_path, body, rules):
    """检查文件清理路径和空宽泛异常处理。

    Args:
        tmp_path: 临时目录。
        body: 示例函数体。
        rules: 预期规则。
    """
    from textwrap import indent

    row = review(
        tmp_path, {"app.py": "def run():\n" + indent(body, " ")}, "python-cleanup"
    )
    assert row["status"] == ("fail" if rules else "pass"), row
    assert [item["rule"] for item in row["findings"]] == rules


def test_priorities(tmp_path):
    """检查风险排序、链路展示和未完成证据提示。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {
            "a.py": "def tick(): work()\ndef work(): time.sleep(1)\nnode.create_timer(1,tick)"
        },
    )
    report = dict(
        root=str(tmp_path),
        profile="full",
        files={"a.py": "python"},
        version="test",
        exit_code=2,
        inventory=dict(
            languages=["python"],
            input_hashes={},
            outside_source=[],
            package_manifests=[],
        ),
        results=[
            row,
            dict(id="tests", status="error", reason="工具缺失"),
            dict(id="later", status="not-run", selected=False),
        ],
    )
    report["completeness"] = completeness(dict(checks=[row["id"]], commands=[]), report)
    write_report(tmp_path, report)
    assert [
        item["priority"]
        for item in json.loads((tmp_path / "report.json").read_text())["risks"]
    ] == ["P0", "P1"]
    for ext in ("txt", "html"):
        content = (tmp_path / f"report.{ext}").read_text()
        assert "→ a.py:1 work" in content and "→ a.py:2 time.sleep" in content


def test_bind_member(tmp_path):
    """跟踪绑定的成员函数和类外实现。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {
            "node.hpp": "class C { void start(){create_wall_timer(d,std::bind(&C::tick,this));} void tick(); void poll(); };",
            "node.cpp": "void C::tick(){this->poll();} void C::poll(){f.wait();}",
        },
    )
    assert row["status"] == "fail", row
    assert [site["target"] for site in row["findings"][0]["call_chain"]] == [
        "this->poll",
        "f.wait",
    ]


@pytest.mark.parametrize("prefix,status", [("await ", "fail"), ("", "pass")])
def test_coroutine(tmp_path, prefix, status):
    """创建协程不会立即执行协程体。

    Args:
        tmp_path: 临时目录。
        prefix: 是否等待协程。
        status: 预期结论。
    """
    row = review(
        tmp_path,
        {
            "app.py": f"async def tick(): {prefix}helper()\nasync def helper(): time.sleep(1)\nnode.create_timer(1,tick)"
        },
    )
    assert row["status"] == status, row


@pytest.mark.parametrize("update", ["self.items[0]=1", "self.items.append(1)"])
def test_container(tmp_path, update):
    """识别通过字段容器进行的共享写入。

    Args:
        tmp_path: 临时目录。
        update: 更新容器的语句。
    """
    row = review(
        tmp_path,
        {"node.py": f"""class Node:
 def start(self):
  self.create_timer(1,self.tick)
  self.create_timer(1,self.read)
 def tick(self): {update}
 def read(self): print(self.items)
"""},
    )
    assert row["exceptions"][0]["rule"] == "ROS-SHARED"


def test_shadowed(tmp_path):
    """局部重绑定时不能把外部同名函数作为已确认目标。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {
            "app.py": "def work(): time.sleep(1)\ndef tick():\n work=lookup()\n work()\nnode.create_timer(1,tick)"
        },
    )
    assert row["status"] == "pass"
    assert json.loads((tmp_path / "ros2-callbacks/callbacks.json").read_text())[0][
        "unresolved"
    ]


@pytest.mark.parametrize(
    "decl,call",
    [
        ("Worker w", "w.run()"),
        ("Worker *w", "w->run()"),
        ("std::unique_ptr<Worker> w", "w->run()"),
        ("std::shared_ptr<Worker> w", "this->w->run()"),
    ],
)
def test_member_types(tmp_path, decl, call):
    """跨类解析对象及原始和智能指针。

    Args:
        tmp_path: 临时目录。
        decl: 字段声明。
        call: 调用表达式。
    """
    row = review(
        tmp_path,
        {
            "n.hpp": f"namespace app {{ class N {{ {decl}; void start(){{create_wall_timer(d,[this](){{{call};}});}} }}; }}",
            "worker.cpp": "namespace app { void Worker::run(){future.wait();} }",
        },
    )
    assert row["status"] == "fail", row
    assert row["findings"][0]["file"] == "worker.cpp"
    assert row["calls"] == dict(resolved=1, blocking=1, unresolved=0)


def test_shadowed_field(tmp_path):
    """局部变量遮蔽成员时避免错误关联。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {
            "n.cpp": "class N { Worker w; void start(){create_wall_timer(d,[this](){ Other w; w.run(); });} }; void Worker::run(){f.wait();}"
        },
    )
    assert row["status"] == "pass" and row["calls"]["unresolved"] == 1


@pytest.mark.parametrize(
    "guard,expected",
    [
        ("", 1),
        ("std::lock_guard<std::mutex> lock(m);", 0),
        ("std::scoped_lock lock{m};", 0),
        ("{std::scoped_lock lock(m);}", 1),
        ("std::scoped_lock lock(other);", 1),
    ],
)
def test_cpp_shared(tmp_path, guard, expected):
    """类外定义与匿名回调共享字段，保护锁仅在语句块内有效。

    Args:
        tmp_path: 临时目录。
        guard: 写入前的锁语句。
        expected: 预期复核项数量。
    """
    row = review(
        tmp_path,
        {
            "n.hpp": "class N { int x; std::mutex m; void start(){create_wall_timer(d,[this](){write();});create_wall_timer(d,[this](){std::lock_guard<std::mutex> l(m); use(x);});} };",
            "n.cpp": f"void N::write(){{{guard}this->x++;}}",
        },
    )
    assert row["status"] == "pass", row
    assert [item["rule"] for item in row["exceptions"]] == ["ROS-SHARED"] * expected


@pytest.mark.parametrize(
    "body,status",
    [
        ("while True: retry()", "fail"),
        ("while not ready(): retry()", "fail"),
        ("while not ready() and budget: retry()", "pass"),
        ("event.wait(timeout=None)", "fail"),
        ("event.wait(timeout=1)", "pass"),
        ("while True: break", "pass"),
    ],
)
def test_wait(tmp_path, body, status):
    """识别无上限等待与循环，保留已显式限制的执行路径。

    Args:
        tmp_path: 临时目录。
        body: 回调内容。
        status: 预期结果。
    """
    row = review(tmp_path, {"n.py": f"def tick():\n {body}\nnode.create_timer(1,tick)"})
    assert row["status"] == status, row


@pytest.mark.parametrize(
    "body,status",
    [
        ("while(true){retry();}", "fail"),
        ("for(;;){}", "fail"),
        ("while(!ready()){retry();}", "fail"),
        ("while(!ready()){if(timeout())break;}", "pass"),
        ("for(int i=0;i<10;i++){retry();}", "pass"),
    ],
)
def test_cpp_retry(tmp_path, body, status):
    """检查 C++ 有限和无限重试。

    Args:
        tmp_path: 临时目录。
        body: 回调内容。
        status: 预期结果。
    """
    row = review(
        tmp_path, {"n.cpp": f"void start(){{create_wall_timer(d,[](){{{body}}});}}"}
    )
    assert row["status"] == status, row


def test_partial_parse(tmp_path):
    """多文件解析失败时保留已确认的问题并拒绝通过。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {
            "node.py": "node.create_timer(1, lambda: time.sleep(1))",
            "bad.cpp": "void invalid( {",
            "bad.py": "def invalid(",
        },
    )
    assert row["status"] == "error"
    assert row["unparsed_files"] == ["bad.cpp", "bad.py"]
    assert row["findings"][0]["rule"] == "ROS-BLOCKING"


@pytest.mark.parametrize("result", ["const Value &", "Value &&", "Value & /* ref */"])
@pytest.mark.parametrize("field", ["Reader &reader", "Reader reader"])
def test_reference_chain(tmp_path, result, field):
    """跨文件展开引用字段和引用返回值的调用并定位等待点。

    Args:
        tmp_path: 临时项目根目录。
        result: 成员函数的返回声明。
        field: 读取器字段。
    """
    row = review(
        tmp_path,
        {
            "node.hpp": "namespace app { class N { Worker *worker; void start(){create_wall_timer(d,[this](){worker->map();});} }; }",
            "worker.hpp": f"namespace app {{ struct Worker {{ {field}; {result} map() {{return reader.map();}} }}; }}",
            "reader.cpp": f"namespace app {{ {result} Reader::map() {{future.wait(); return get();}} }}",
        },
    )
    assert row["status"] == "fail", row
    (issue,) = row["findings"]
    assert [site["file"] for site in issue["call_chain"]] == [
        "node.hpp",
        "worker.hpp",
        "reader.cpp",
    ]
    assert row["calls"]["resolved"] == 2


def test_reference_overload(tmp_path):
    """引用返回的重载也参与歧义判定，不能随意选择同名实现。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {
            "node.cpp": "void start(){create_wall_timer(d,[](){read(1);});}",
            "a.cpp": "int &read(int i){return value;}",
            "b.cpp": "int read(double i){future.wait(); return 0;}",
        },
    )
    assert row["calls"] == dict(resolved=0, unresolved=1, blocking=0)


@pytest.mark.parametrize(
    "registration", ["node.create_timer(1,cb)", "node.create_timer(1,lambda:cb())"]
)
def test_package_reexport(tmp_path, registration):
    """跨包重导出的回调和辅助函数均可定位真实阻塞点。

    Args:
        tmp_path: 测试工程根目录。
        registration: 直接注册或经匿名回调调用。
    """
    row = review(
        tmp_path,
        {
            "node.py": "from pkg import exported as cb\n" + registration,
            "pkg/__init__.py": "from .api import invoke as exported",
            "pkg/api.py": "from .worker import tick as invoke",
            "pkg/worker.py": "import time\ndef tick(): time.sleep(1)",
        },
    )
    assert row["status"] == "fail", row
    assert row["findings"][0]["file"] == "pkg/worker.py"


@pytest.mark.parametrize(
    "source",
    [
        "from pkg import exported as tick",
        "from .worker import tick\ntick=other",
        "from .worker import tick\nfrom .other import tick",
    ],
)
def test_ambiguous_reexport(tmp_path, source):
    """循环重导出、赋值和重复导入均不能猜测回调入口。

    Args:
        tmp_path: 测试目录。
        source: 含歧义的模块。
    """
    row = review(
        tmp_path,
        {
            "node.py": "from pkg import exported\nnode.create_timer(1,exported)",
            "pkg/__init__.py": "from .api import tick as exported",
            "pkg/api.py": source,
            "pkg/worker.py": "def tick(): pass",
        },
    )
    assert row["status"] == "error" and row["exceptions"]


@pytest.mark.parametrize(
    "call", ["getattr(obj, method)()", "handlers[key]()", "factory()()"]
)
def test_dynamic_call_review(tmp_path, call):
    """动态目标单列人工复核，记录真实调用位置和注册来源。

    Args:
        tmp_path: 工程根目录。
        call: 无法静态绑定的调用。
    """
    row = review(
        tmp_path, {"node.py": "def cb():\n " + call + "\nnode.create_timer(1,cb)"}
    )
    (review_item,) = row["exceptions"]
    assert review_item["rule"] == "ROS-DYNAMIC" and review_item["line"] == 2
    assert "node.py:3" in review_item["reason"]
    assert row["calls"]["unresolved"] >= 1


@pytest.mark.parametrize(
    "binding", ["getattr(self,'tick')", "lambda:getattr(self,'tick')()"]
)
def test_constant_getattr(tmp_path, binding):
    """静态展开常量方法名，定位内部阻塞调用。

    Args:
        tmp_path: 测试目录。
        binding: 直接注册或匿名回调内调用。
    """
    row = review(
        tmp_path,
        {
            "node.py": f"class N:\n def tick(self): time.sleep(1)\n def start(self): self.create_timer(1,{binding})"
        },
    )
    assert row["status"] == "fail", row
    assert row["findings"][0]["line"] == 2


@pytest.mark.parametrize(
    "prefix",
    ["getattr=lookup", "from helpers import getattr", "def getattr(obj,name): pass"],
)
def test_shadowed_getattr(tmp_path, prefix):
    """同名函数或变量遮蔽内置查找时保留不确定状态。

    Args:
        tmp_path: 临时目录。
        prefix: 遮蔽声明。
    """
    row = review(
        tmp_path,
        {
            "node.py": prefix
            + "\nclass N:\n def tick(self): pass\n def start(self): self.create_timer(1,getattr(self,'tick'))"
        },
    )
    assert row["status"] == "error"


def test_unresolved_categories(tmp_path):
    """按注册点保留路径，另按文件、行和目标去重。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {
            "n.cpp": "void work(){ std::move(x); p->run(); Clock::now(); f(); RCLCPP_INFO(x); } void tick(){work();} void start(){create_wall_timer(t,tick);create_wall_timer(t,tick);}"
        },
    )
    assert row["calls"]["unresolved"] == 10 and row["unresolved_locations"] == 5
    assert row["unresolved_categories"] == {
        key: 2
        for key in [
            "std-qualified",
            "attribute",
            "qualified",
            "simple",
            "ros-macro-like",
        ]
    }
    reports = json.loads((tmp_path / "ros2-callbacks/callbacks.json").read_text())
    assert all(
        site["via"][0]["target"] == "work"
        for item in reports
        for site in item["unresolved"]
    )


@pytest.mark.parametrize("decorator", ["staticmethod", "classmethod"])
def test_reexport_class_method(tmp_path, decorator):
    """通过包转发与别名定位类回调的阻塞点。

    Args:
        tmp_path: 临时项目目录。
        decorator: 显式方法装饰器。
    """
    args = "cls" if decorator == "classmethod" else ""
    row = review(
        tmp_path,
        {
            "app.py": "from pkg import Timer as T\nnode.create_timer(1,T.tick)",
            "pkg/__init__.py": "from .work import Worker as Timer",
            "pkg/work.py": f"import time\nclass Worker:\n @{decorator}\n def tick({args}): time.sleep(1)",
        },
    )
    assert row["status"] == "fail" and row["findings"][0]["file"] == "pkg/work.py"


@pytest.mark.parametrize(
    "extra", ["Worker = other", "class Worker: pass", "Worker = None"]
)
def test_class_target_ambiguous(tmp_path, extra):
    """遇到类重绑定或重名时保留未解析状态。

    Args:
        tmp_path: 临时项目目录。
        extra: 造成歧义的模块级定义。
    """
    from code_supervisor.call_index import PythonIndex

    (tmp_path / "work.py").write_text(
        "class Worker:\n @staticmethod\n def tick(): pass\n" + extra
    )
    assert PythonIndex(tmp_path, ["work.py"]).exported("work.Worker.tick")[1] is None


def test_async_blocks(tmp_path):
    """识别协程内直接阻塞，避免对嵌套同步函数误报。

    Args:
        tmp_path: 临时源码目录。
    """
    source = "async def task():\n def nested(): time.sleep(1)\n await asyncio.sleep(0)\n subprocess.run(['job'])"
    row = review(tmp_path, {"app.py": source}, "python-cleanup")
    assert [(item["rule"], item["line"]) for item in row["findings"]] == [
        ("PY-ASYNC-BLOCK", 4)
    ]


def test_action_wait(tmp_path):
    """确认等待 Action 服务的回调可被定位。

    Args:
        tmp_path: 临时源码目录。
    """
    row = review(
        tmp_path,
        {"app.py": "def tick(): client.wait_for_server()\nnode.create_timer(1,tick)"},
    )
    assert row["calls"]["blocking"] == 1


def test_zero_bounds():
    """验证接口字段上限不能为零。"""
    from code_supervisor.ros import field_issues

    rows = list(
        field_issues(
            "A.msg",
            [
                "string<=0 a",
                "int32[<=0] b",
                "int32[0] c",
                "int32[] d",
                "string<=10 label",
            ],
        )
    )
    assert [r["line"] for r in rows] == [1, 2, 3]


@pytest.mark.parametrize(
    "spin, extra, expected",
    [
        ("rclcpp::spin(n);", "", 0),
        ("executor.spin();", "", 1),
        ("rclcpp::spin(other);", "", 1),
        ("n = other; rclcpp::spin(n);", "", 1),
        ("rclcpp::spin(n);", "create_wall_timer(d,[this](){use(x);},group);", 1),
    ],
)
def test_default_group_schedule(tmp_path, spin, extra, expected):
    """只在同一节点默认互斥组有直接调度证据时归档访问。

    Args:
        tmp_path: 临时源码目录。
        spin: 执行器调用。
        extra: 额外注册语句。
        expected: 预期人工复核数。
    """
    row = review(
        tmp_path,
        {
            "n.cpp": """
class N : public rclcpp::Node {
  int x;
  void start(){
    create_wall_timer(d,[this](){x++;});
    create_service<S>("read",[this](){use(x);});
"""
            + extra
            + "}}; int main(){auto n = std::make_shared<N>();"
            + spin
            + "}"
        },
    )
    assert [item["rule"] for item in row["exceptions"]] == ["ROS-SHARED"] * expected
    assert len(row["serialized_accesses"]) == 1 - expected


@pytest.mark.parametrize(
    "storage, spin, extra, pairs",
    [
        ("inline static ", "rclcpp::spin(n);", "", []),
        ("", "if(auto n = other; n){rclcpp::spin(n);}", "", []),
        ("", "if((n = other)){rclcpp::spin(n);}", "", []),
        (
            "",
            "if(enabled){rclcpp::spin(n);}",
            "create_wall_timer(d,[this](){x++;});",
            [[1, 2], [1, 3], [2, 3]],
        ),
    ],
)
def test_schedule_evidence(tmp_path, storage, spin, extra, pairs):
    """静态字段与遮蔽变量保留复核，串行回调按注册对去重。

    Args:
        tmp_path: 临时目录。
        storage: 字段存储说明符。
        spin: 执行器入口。
        extra: 第三个注册点。
        pairs: 可以确认串行的注册对。
    """
    row = review(
        tmp_path,
        {
            "n.cpp": "class N : public rclcpp::Node {"
            + storage
            + """
    int x = 0;
    void start(){
      create_wall_timer(d,[this](){x++;});
      create_wall_timer(d,[this](){use(x);});
    """
            + extra
            + "}}; int main(){auto n = std::make_shared<N>();"
            + spin
            + "}"
        },
    )
    assert row["status"] == "pass"
    assert [item["rule"] for item in row["exceptions"]] == (
        [] if pairs else ["ROS-SHARED"]
    )
    assert sorted(item["registrations"] for item in row["serialized_accesses"]) == pairs


@pytest.mark.parametrize(
    "base, storage, receiver, capture, spin, serial",
    [
        ("rclcpp::Node", "mutable ", "", "this", "rclcpp::spin(n);", True),
        ("rclcpp::Node", "static ", "", "this", "rclcpp::spin(n);", False),
        ("rclcpp::Node", "", "other.", "this", "rclcpp::spin(n);", False),
        ("rclcpp::Node", "", "", "=", "rclcpp::spin(n);", False),
        ("rclcpp::Node", "", "", "this", "rclcpp::spin(n, opts);", False),
        ("Wrapper", "", "", "this", "rclcpp::spin(n);", False),
    ],
)
def test_schedule_provenance(tmp_path, base, storage, receiver, capture, spin, serial):
    """只有直接注册的默认组回调可提供文件、行号及字段证据。

    Args:
        tmp_path: 临时目录。
        base: 节点基类。
        storage: 成员说明符。
        receiver: 注册调用接收者。
        capture: lambda 捕获列表。
        spin: 调度表达式。
        serial: 是否能关联串行调度。
    """
    source = f"""class N : public {base} {{
        {storage}int x;
        void start(){{
          {receiver}create_subscription<T>("topic", qos, [{capture}](){{x++;}});
          create_wall_timer(d,[this](){{use(x);}});
        }}
    }};
    int main(){{
      auto n = std::make_shared<N>();
      // n 的调度与节点初始化分开
      init_logging();
      {spin}
    }}
    """
    row = review(tmp_path, {"n.cpp": source})
    assert row["status"] == "pass"
    if serial:
        (evidence,) = row["serialized_accesses"]
        assert evidence["file"] == "n.cpp"
        assert evidence["spin_line"] == 12
        assert evidence["field"] == "N::x"
        assert evidence["registrations"] == [1, 2]
        assert not row["exceptions"]
    else:
        assert [item["rule"] for item in row["exceptions"]] == ["ROS-SHARED"]
        assert not row["serialized_accesses"]
