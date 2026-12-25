"""复核嵌套 Maven 工程、Python 环境和业务权限检查边界。"""

import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

from code_supervisor import audit, config, inventory, spring, tasks, http_contracts


@pytest.mark.parametrize("folder", ["src", "project"])
def test_maven_snapshot(tmp_path, folder):
    """保留跟踪文件和源码包，过滤 Maven 生成的重复 Java 及测试报告。

    Args:
        tmp_path: 临时目录。
        folder: 用于验证目录名称独立性的根目录。
    """
    root = tmp_path / folder
    mod = root / "module"
    mod.mkdir(parents=True)
    (mod / "pom.xml").write_text("<project/>")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    for file in ["src/main/java/target/Real.java", "target/kept/Tracked.java"]:
        path = mod / file
        path.parent.mkdir(parents=True)
        path.touch()
    subprocess.run(
        ["git", "add", "-f", "module/target/kept/Tracked.java"], cwd=root, check=True
    )
    cfg = dict(source=["."], exclude=[])
    files = config.discover(root, cfg)
    assert len(files) == 2
    before = inventory.project_inventory(root, cfg, files, tmp_path)["input_hashes"]
    for file in [
        "target/kept/Duplicate.java",
        "target/jakarta/Copy.java",
        "target/surefire-reports/TEST-A.xml",
    ]:
        path = mod / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("generated")
    assert config.discover(root, cfg) == files
    after = inventory.project_inventory(root, cfg, files, tmp_path)["input_hashes"]
    assert before == after
    copy = tasks.snapshot(root, tmp_path, dict(inputs=["module"]))
    assert (copy / "module/target/kept/Tracked.java").is_file()
    assert not (copy / "module/target/surefire-reports").exists()
    (mod / "src/main/java/target/Real.java").write_text("class Real {}")
    assert (
        inventory.project_inventory(root, cfg, files, tmp_path)["input_hashes"]
        != before
    )


def test_python_environment(tmp_path, monkeypatch):
    """只自动选择唯一环境，保留已有项目设置，拒绝无效解释器。

    Args:
        tmp_path: 临时 Python 工程。
        monkeypatch: 隔离解释器选择变量。
    """
    monkeypatch.delenv("SUPERVISOR_PYRIGHT_PYTHON", raising=False)
    out = tmp_path / "out"
    out.mkdir()
    env = tmp_path / ".venv"
    env.mkdir()
    settings = env / "pyvenv.cfg"
    settings.write_text("include-system-site-packages = false")
    project = tmp_path / "pyproject.toml"
    project.write_text("[tool.pyright]\nvenv='custom'\n")
    assert audit.pyright_environment(tmp_path, {}, out) == ([], "项目配置")
    project.write_text("[tool.black]\n")
    assert audit.pyright_environment(tmp_path, {}, out)[1] == str(env)
    cfg = tmp_path / "pyrightconfig.json"
    cfg.write_text('{"extraPaths":["backend"]}')
    args, name = audit.pyright_environment(tmp_path, {}, out)
    assert name == str(env)
    data = json.loads(Path(args[1]).read_text())
    assert data["extends"] == str(cfg) and data["venv"] == ".venv"
    assert str(tmp_path / "backend") in data["extraPaths"]
    settings.write_text("include-system-site-packages = true")
    (env / "bin").mkdir()
    (env / "bin/python").symlink_to(sys.executable)
    lib = (
        env
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages"
    )
    lib.mkdir(parents=True)
    args, name = audit.pyright_environment(tmp_path, {}, out)
    assert args[-2:] == ["--pythonpath", str(Path(sys.executable).resolve())]
    assert str(lib) in json.loads(Path(args[1]).read_text())["extraPaths"]
    cfg.write_text('{"venv":"existing"}')
    assert not audit.pyright_environment(tmp_path, {}, out)[0]
    monkeypatch.setenv("SUPERVISOR_PYRIGHT_PYTHON", "missing")
    with pytest.raises(tasks.CheckError):
        audit.pyright_environment(tmp_path, {}, out)
    monkeypatch.setenv("SUPERVISOR_PYRIGHT_PYTHON", sys.executable)
    assert audit.pyright_environment(tmp_path, {}, out)[0] == [
        "--pythonpath",
        sys.executable,
    ]


def test_internal_access_evidence(tmp_path):
    """内部检查只是核对证据，禁止仅凭方法名或条件调用判定已经授权。

    Args:
        tmp_path: Java 项目。
    """
    (tmp_path / "app.yml").write_text("spring.application.name: service")
    (tmp_path / "Api.java").write_text("""
@RestController class Api {
 private void admin() { if (!SecurityUtils.isAdmin(actor)) throw new ServiceException("denied",403); }
 @GetMapping("/safe") void read() { admin(); }
 @GetMapping("/conditional") void conditional(){ if (flag) admin(); }
 @GetMapping("/noop") void noop(){ SecurityUtils.isAdmin(actor); }
 @RequiresPermissions("x") @GetMapping("/annotated") void annotated() {}
}
""")
    options = dict(contract=dict(services={".": "app.yml"}, require_permissions=True))
    result = spring.spring(tmp_path, {"Api.java": "java"}, options, tmp_path)
    assert result["status"] == "fail"
    issues = result["findings"]
    assert [i["rule"] for i in issues] == ["RUOYI-PERMISSION"] * 3
    assert [i.get("internal_guard") for i in issues] == [
        "admin -> SecurityUtils.isAdmin",
        None,
        None,
    ]


def test_local_http_wrappers(tmp_path):
    """跟随局部地址构造器并区分普通回调，覆盖 WebFlux 路由。

    Args:
        tmp_path: 前后端测试工程。
    """
    modules = Path(
        os.environ.get(
            "FRONTEND_NODE_MODULES",
            Path(__file__).resolve().parents[1] / "node_modules",
        )
    )
    if not (modules / "typescript").is_dir():
        if os.environ.get("SUPERVISOR_REQUIRE_FRONTEND") == "1":
            pytest.fail("前端 CI 依赖缺失")
        pytest.skip("需要 TypeScript")
    (tmp_path / "node_modules").symlink_to(modules.resolve(), target_is_directory=True)
    (tmp_path / "app.yml").write_text("""spring:
  application: {name: app}
  cloud:
    gateway:
      server:
        webflux:
          routes: [{uri: 'lb://app', predicates: ['Path=/app/**'], filters: ['StripPrefix=1']}]
""")
    (tmp_path / "Api.java").write_text("""@RestController class Api {
 @GetMapping("/item/{id}") void get() {}
 @PostMapping("/write") void write() {}
}""")
    (tmp_path / "main.js").write_text("""
const post = (url,data) => request({url,method:'post',data})
post('/app/write',{})
post('/app/missing',{})
export default {methods:{
 url(row) {return '/app/item/' + row.id},
 show(row) {return request({url:this.url(row)})},
 load(request) {return request()}
}}
""")
    result = http_contracts.http(
        tmp_path,
        {"Api.java": "java", "main.js": "javascript"},
        dict(contract=dict(services={".": "app.yml"}, gateway="app.yml")),
        tmp_path,
    )
    assert result["status"] == "fail"
    assert result["checked_requests"] == 3
    assert result["callback_references"] == [
        dict(file="main.js", line=8, name="request")
    ]
    assert [issue["line"] for issue in result["findings"]] == [4]


def test_guard_chain(tmp_path):
    """显式类型的委托可以追踪，重载冲突与字段遮蔽不能推断。

    Args:
        tmp_path: 控制器和服务源码目录。
    """
    (tmp_path / "app.yml").write_text("spring.application.name: app")
    (tmp_path / "Policy.java").write_text("""
package auth;
public class Policy {
 public void check(){ if (!SecurityUtils.hasRole("owner")) throw new Denied(); }
 public void verify(String key){ if (!SecurityUtils.isAdmin(key)) throw new Denied(); }
 public void verify(int key){}
}
""")
    (tmp_path / "Api.java").write_text("""
package api;
import auth.Policy;
@RestController class Api {
 private Policy policy;
 @GetMapping("/test") void read(){ policy.check(); }
 @GetMapping("/shadow") void shadow(Object policy){ policy.check(); }
 @GetMapping("/overload") void other(){ policy.verify(1); }
}
@FeignClient("app") interface Remote {
 @GetMapping("/test") void fetch();
}
""")
    result = spring.spring(
        tmp_path,
        {"Policy.java": "java", "Api.java": "java"},
        dict(contract=dict(services={".": "app.yml"}, require_permissions=True)),
        tmp_path,
    )
    assert result["status"] == "fail"
    trace = "Policy.check -> SecurityUtils.hasRole"
    assert [i.get("internal_guard") for i in result["findings"]] == [trace, None, None]
    assert len(result["client_guards"]) == 1
    assert result["client_guards"][0]["guard"] == trace


def test_proxy_handler(tmp_path, monkeypatch):
    """核对重写规则、只读挂载、入口端口和读写分支。

    Args:
        tmp_path: 模拟容器工程。
        monkeypatch: 提供固定的前后端解析结果。
    """
    (tmp_path / "compose.yml").write_text("""services:
  app:
    command: [python, /app/server.py]
    volumes: ['./backend:/app:ro']
""")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend/server.py").write_text("""
def handler():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self): self.dispatch(False)
        def do_POST(self): self.dispatch(True)
        def dispatch(self, write):
            if not write and self.path.startswith('/view/'): pass
            elif write and self.path == '/send': pass
    return Handler
ThreadingHTTPServer(('0.0.0.0', 8080), handler()).serve_forever()
""")
    conf = tmp_path / "server.conf"
    text = "location /api/job/ { rewrite ^/api/job/(.*)$ /$1 break; proxy_pass http://app:8080; }"
    conf.write_text(text)
    opts = dict(compose="compose.yml", nginx="server.conf")
    files = {"backend/server.py": "python"}
    target = http_contracts.handler_index(tmp_path, opts, files)[1]
    assert target[:2] == ("app", "backend/server.py")
    assert [(r["verb"], r["path"], r["prefix"]) for r in target[2]] == [
        ("GET", "/view/", True),
        ("POST", "/send", False),
    ]
    (tmp_path / ".env.production").write_text("VUE_APP_BASE_API=/api")
    conf.write_text(text + "\nlocation /api/ { proxy_pass http://gateway:8080; }")
    calls = [
        dict(line=i, path=path, verb=verb)
        for i, (path, verb) in enumerate(
            [
                ("/job/view/id", "GET"),
                ("/job/send", "POST"),
                ("/job/send", "GET"),
                ("/job/send/more", "POST"),
            ],
            1,
        )
    ]
    (tmp_path / "requests.json").write_text(
        json.dumps([dict(file="app.js", calls=calls)])
    )
    monkeypatch.setattr(
        http_contracts, "spring", Mock(return_value=dict(status="pass", endpoints=[]))
    )
    monkeypatch.setattr(http_contracts, "routing", Mock(return_value=[]))
    monkeypatch.setattr(
        http_contracts, "execute", Mock(return_value=dict(status="pass"))
    )
    result = http_contracts.http(
        tmp_path, {**files, "app.js": "javascript"}, opts, tmp_path
    )
    assert result["status"] == "error"
    assert result["checked_requests"] == 0
    assert [r.get("forwarded") for r in result["alternate_routes"]] == [
        "/view/id",
        "/send",
        None,
        None,
    ]
    assert not http_contracts.handler_index(tmp_path, opts, {})
    conf.write_text(text + " " + text.replace("/job/", "/task/"))
    assert not http_contracts.handler_index(tmp_path, opts, files)
    conf.write_text(text.replace("8080", "8081"))
    assert not http_contracts.handler_index(tmp_path, opts, files)[1][2]
    conf.write_text(text.replace("/$1", "/other/$1"))
    assert not http_contracts.handler_index(tmp_path, opts, files)
    (tmp_path / "compose.yml").write_text("services: []")
    with pytest.raises(http_contracts.CheckError, match="services"):
        http_contracts.handler_index(tmp_path, opts, files)


def test_imported_arguments(tmp_path):
    """不同调用点独立核对，不以单个成功样本掩盖动态值和删除操作。

    Args:
        tmp_path: 前后端工程目录。
    """
    modules = Path(
        os.environ.get(
            "FRONTEND_NODE_MODULES",
            Path(__file__).resolve().parents[1] / "node_modules",
        )
    )
    if not (modules / "typescript").is_dir():
        if os.environ.get("SUPERVISOR_REQUIRE_FRONTEND") == "1":
            pytest.fail("前端 CI 依赖缺失")
        pytest.skip("需要 TypeScript")
    (tmp_path / "node_modules").symlink_to(modules.resolve(), target_is_directory=True)
    (tmp_path / "app.yml").write_text("""spring:
  application: {name: demo}
  cloud:
    gateway:
      routes: [{uri: 'lb://demo', predicates: ['Path=/api/**'], filters: ['StripPrefix=1']}]
""")
    (tmp_path / "Api.java").write_text("""@RestController class Api {
 @GetMapping("/search") void search(@RequestParam("q") String q) {}
 @PostMapping("/upload") void upload(@RequestParam("image") MultipartFile image) {}
}""")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/api.js").write_text("""
export function search(params){return request({url:'/api/search',params})}
export function upload(data){return request({url:'/api/upload',method:'post',data})}
""")
    page = tmp_path / "src/view.js"
    page.write_text("""
import {search as lookup,upload} from '@/api'
lookup({q:'one'})
const data = new FormData()
data.append('image', blob)
upload(data)
""")
    files = {
        "Api.java": "java",
        "src/api.js": "javascript",
        "src/view.js": "javascript",
    }
    options = dict(contract=dict(services={".": "app.yml"}, gateway="app.yml"))
    for i in range(3):
        out = tmp_path / str(i)
        out.mkdir()
        result = http_contracts.http(tmp_path, files, options, out)
        if i == 0:
            assert result["status"] == "pass", result
            assert result["checked_requests"] == 2
            assert result["argument_bindings"][1]["form"][0]["form"] == ["image"]
            original = page.read_text()
            page.write_text(
                original.replace("'one'", "null").replace("blob", "undefined")
            )
        elif i == 1:
            assert result["status"] == "error"
            assert len(result["unparsed"]) == 2
            page.write_text(
                original + "lookup(unknown)\ndata.delete('image')\nupload(data)\n"
            )
        else:
            assert result["status"] == "error"
            assert len(result["unparsed"]) == 2
