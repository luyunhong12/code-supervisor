"""跨模块请求、网关和容器代理的端到端静态解析回归。"""

import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from code_supervisor import http_contracts
from code_supervisor.compose_links import compose, proxy_targets
from code_supervisor.tasks import CheckError


def test_proxy_scope(tmp_path):
    """验证同名变量的覆盖、继承、请求路径及条件分支的不确定性。

    Args:
        tmp_path: 临时代理配置。
    """
    nginx = """server {
  set $host_name api;
  set $backend "http://${host_name}:8080"; # proxy_pass $bad;
  location /a { set $backend http://other:90; proxy_pass $backend; }
  location /b {
    proxy_pass ${backend}$request_uri;
  }
}"""
    assert proxy_targets(nginx) == [(4, "http://other:90"), (6, "http://api:8080/")]
    (tmp_path / "stack.yml").write_text(
        "services: {web: {}, api: {expose: [8080]}, other: {}}"
    )
    path = tmp_path / "nginx.conf"
    path.write_text(nginx)
    args = (
        tmp_path,
        {},
        dict(proxy="web", compose="stack.yml", nginx=path.name),
        tmp_path,
    )
    result = compose(*args)
    assert [(item["rule"], item["line"]) for item in result["findings"]] == [
        ("PROXY-PORT", 4)
    ]
    path.write_text(
        "set $a http://api:8080; if ($x) { set $a http://other; } proxy_pass $a;"
    )
    with pytest.raises(CheckError):
        compose(*args)


def test_precedence():
    """静态方法优先于变量方法，同等具体的重复声明仍需报错。"""
    routes = [("/api", 1, "backend")]
    static = dict(
        service="backend",
        path="/task/list",
        verb="GET",
        params=["RequestParam:q:String"],
    )
    with pytest.raises(http_contracts.Unresolved, match="multipart"):
        http_contracts.mismatch(
            dict(verb="GET", path="/api/task/list", params=["q"]),
            routes,
            [static | dict(params=["RequestParam:q:MultipartFile"])],
        )
    variable = static | dict(path="/task/{id}", params=["PathVariable:id:Integer"])
    call = dict(verb="GET", path="/api/task/list", params=["q"])
    assert http_contracts.mismatch(call, routes, [variable, static]) is None
    assert http_contracts.mismatch(call, routes, [static, static, variable])
    assert "缺少" in http_contracts.mismatch(
        call | dict(params=[]), routes, [static, variable]
    )
    with pytest.raises(http_contracts.Unresolved):
        http_contracts.mismatch(
            call | dict(params=[], paramsDynamic=True), routes, [static]
        )


def test_frontend_resolution(tmp_path, monkeypatch):
    """真实运行 TypeScript 解析器，验证常量导入、局部遮蔽、动态分支和诊断保留。

    Args:
        tmp_path: 独立前端目录。
        monkeypatch: 模拟 Spring 已取得部分端点并报错。
    """
    root = Path(__file__).resolve().parents[1]
    modules = Path(os.environ.get("FRONTEND_NODE_MODULES", root / "node_modules"))
    if not (modules / "typescript").is_dir():
        if os.environ.get("SUPERVISOR_REQUIRE_FRONTEND") == "1":
            pytest.fail("前端 CI 依赖缺失")
        pytest.skip("需要 npm ci --ignore-scripts 安装 TypeScript")
    (tmp_path / "node_modules").symlink_to(modules.resolve(), target_is_directory=True)
    (tmp_path / "gateway.yml").write_text("""spring:
  cloud:
    gateway:
      routes:
        - uri: 'lb://${service}'
          predicates: ['Path=/api/**,/alt/**']
          filters: [CacheRequestFilter, ValidateCodeFilter, StripPrefix=1]
""")
    (tmp_path / "paths.js").write_text("""
throw Error("不能执行项目源码")
export const paths = Object.fromEntries(['list'].map(key => [key, '/api/' + key]))
export const defaults = {q: 10}
""")
    (tmp_path / "page.vue").write_text("""<script setup>
import {paths,defaults} from './paths.js'
const key = 'n'
const params = {...defaults, [key]: 1}
request(paths.list, {params})
function load(params) {
  request({url: paths.list, params})
  request({url: paths.list, params: {...params, q: 1}})
  request({url: runtimePath})
}
const config = {url:'/alt/list', params:{q:1}}
axios(config)
axios.get('/api/list')
</script>""")
    files = {"paths.js": "javascript", "page.vue": "javascript"}
    upstream = dict(rule="FEIGN-CONTRACT", file="Api.java", line=1, message="上游诊断")
    server = dict(
        status="fail",
        findings=[upstream],
        endpoints=[
            dict(
                service="backend",
                path="/list",
                verb="GET",
                params=["RequestParam:q:String"],
            )
        ],
    )
    monkeypatch.setattr(http_contracts, "spring", Mock(return_value=server))
    options = dict(
        contract=dict(
            services={}, gateway="gateway.yml", properties={"service": "backend"}
        )
    )
    result = http_contracts.http(tmp_path, files, options, tmp_path)
    assert result["status"] == "error"
    assert result["spring_status"] == "fail"
    assert result["checked_requests"] == 4
    assert result["extracted_requests"] == 5
    assert result["dynamic_params"] == 2
    assert {item["line"] for item in result["unparsed"]} == {7, 9}
    assert result["findings"][0] == upstream
    assert [item["line"] for item in result["findings"][1:]] == [13]
    records = json.loads(Path(result["report"]).read_text())
    assert records[0]["calls"][0]["params"] == ["q", "n"]


def test_no_spring_index(tmp_path, monkeypatch):
    """服务端无法生成索引时保留独立脚本证据，防止把缺失索引报成契约问题。

    Args:
        tmp_path: 报告目录。
        monkeypatch: 模拟不可用的后端索引和独立的脚本解析。
    """
    monkeypatch.setattr(
        http_contracts, "spring", Mock(side_effect=CheckError("索引失败"))
    )
    monkeypatch.setattr(http_contracts, "routing", Mock(return_value=[]))
    monkeypatch.setattr(
        http_contracts, "execute", Mock(return_value={"status": "pass"})
    )
    (tmp_path / "requests.json").write_text(
        json.dumps(
            [dict(file="a.js", calls=[dict(line=1, params=[], verb="GET", path="/")])]
        )
    )
    result = http_contracts.http(tmp_path, {"a.js": "javascript"}, {}, tmp_path)
    assert result["status"] == "error"
    assert result["unparsed"][0]["reason"] == "索引失败"
    assert result["extracted_requests"] == 1
    assert result["checked_requests"] == 0
    assert not result["findings"]


def test_alternate_routes(tmp_path):
    """同一份清单中分辨 Vite、Nginx、网关 Bean 和普通 Controller。

    Args:
        tmp_path: 独立的前后端工程。
    """
    root = Path(__file__).resolve().parents[1]
    modules = Path(os.environ.get("FRONTEND_NODE_MODULES", root / "node_modules"))
    if not (modules / "typescript").is_dir():
        if os.environ.get("SUPERVISOR_REQUIRE_FRONTEND") == "1":
            pytest.fail("前端 CI 依赖缺失")
        pytest.skip("需要 TypeScript")
    (tmp_path / "node_modules").symlink_to(modules.resolve(), target_is_directory=True)
    gateway = tmp_path / "gateway"
    gateway.mkdir()
    (gateway / "app.yml").write_text("""spring:
  application: {name: gateway}
  cloud:
    gateway:
      routes:
        - uri: lb://gateway
          predicates: [Path=/api/**]
          filters: [StripPrefix=1]
""")
    (gateway / "Api.java").write_text("""
@Configuration class Api {
    @Bean RouterFunction route() {
        return RouterFunctions.route(RequestPredicates.GET("/code").and(RequestPredicates.accept(MediaType.TEXT_PLAIN)), handler);
    }
}
@RestController class UserController {
    @GetMapping("/known") void known() {}
}
""")
    (tmp_path / "vite.config.js").write_text("""
import {proxy} from './proxy.js'
function install(server) { server.middlewares.use(proxy()) }
export default {plugins:[{configureServer:install}]}
""")
    (tmp_path / "proxy.js").write_text("""
export function proxy() {
    return (req,res,next) => {
        if (!req.url.startsWith('/base/dev/')) return next()
        res.end()
    }
}
""")
    (tmp_path / "page.js").write_text("""
function request(path){const url='/base'+path; return fetch(url)}
request('/dev/test')
request('/sim/test')
request('/code')
;['/api/known','/api/missing'].map(url=>request(url))
""")
    (tmp_path / ".env.production").write_text("VUE_APP_BASE_API='/base'")
    (tmp_path / "nginx.conf").write_text("""
server {
 location /base/ { proxy_pass http://gateway:8080; }
 location /base/sim/ { set $target http://sim:80; proxy_pass $target; }
}
""")
    files = {
        "gateway/Api.java": "java",
        "page.js": "javascript",
        "vite.config.js": "javascript",
        "proxy.js": "javascript",
    }
    opts = dict(
        nginx="nginx.conf",
        contract=dict(
            services={"gateway": "gateway/app.yml"}, gateway="gateway/app.yml"
        ),
    )
    result = http_contracts.http(tmp_path, files, opts, tmp_path)
    assert result["status"] == "error" and result["spring_status"] == "pass"
    assert [item["via"] for item in result["alternate_routes"]] == [
        "vite",
        "nginx",
        "spring-router",
    ]
    assert result["checked_requests"] == 2 and result["extracted_requests"] == 5
    assert len(result["findings"]) == 1
    assert "GET /api/missing" in result["findings"][0]["message"]
