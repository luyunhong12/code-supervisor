"""验证跨模块 Spring 常量、配置占位符和复合路由。"""

import pytest

from code_supervisor.spring import (
    expand,
    gateway_config,
    service_contract,
    spring,
    nacos_documents,
    nacos_properties,
)
from code_supervisor.tasks import CheckError


def test_annotation_arrays_and_constants(tmp_path):
    """组合类与方法的路径数组，保留显式尾斜杠并匹配跨模块 Feign 客户端。

    Args:
        tmp_path: 临时项目。
    """
    sources = {
        "api/Remote.java": """
        package api;
        import shared.Names;
        import static shared.Names.ITEMS;
        @FeignClient(name=Names.DEVICE, path="/api")
        interface Remote {
            @GetMapping(ITEMS) void list();
            @PostMapping void save();
        }
        """,
        "server/Controller.java": """
        package server;
        @RestController
        @RequestMapping({"/api", "${version:/v1}"})
        class Controller {
            @RequestMapping(path={"/items", "/items/"}, method={RequestMethod.GET, RequestMethod.POST})
            void list() {}
            @PostMapping void save() {}
            @GetMapping("${file.prefix}/{*path}") void resource() {}
        }
        """,
        "shared/Names.java": """
        package shared;
        public interface Names {
            String BASE = "ruoyi-";
            String DEVICE = BASE + "device";
            String ITEMS = "/items";
        }
        """,
    }
    for name, source in sources.items():
        path = tmp_path / name
        path.parent.mkdir()
        path.write_text(source)
    (tmp_path / "app.yml").write_text(
        "spring.application.name: ${SERVICE:${fallback:ruoyi-device}}\n"
        "spring.cloud.nacos.discovery.service: ${spring.application.name}\nversion: /v2\n"
    )
    (tmp_path / "gateway.yml").write_text(
        "spring:\n  cloud:\n    gateway:\n      routes:\n"
        "        - uri: lb://${SERVICE:ruoyi-device}\n"
        "          predicates:\n            - Path=${file.prefix}/**\n"
    )
    contract = {
        "services": {"server": "app.yml"},
        "gateway": "gateway.yml",
        "properties": {"file.prefix": "/statics"},
    }
    assert gateway_config(tmp_path, contract)["routes"][0]["predicates"] == [
        "Path=/statics/**"
    ]
    files = dict.fromkeys(sources, "java")
    result = spring(tmp_path, files, {"contract": contract}, tmp_path)
    assert result["status"] == "pass", result
    assert {(e["verb"], e["path"]) for e in result["endpoints"]} == {
        (verb, prefix + path)
        for prefix in ("/api", "/v2")
        for verb in ("GET", "POST")
        for path in ("/items", "/items/", "/statics/{*path}" if verb == "GET" else "")
    }


def test_partial_index(tmp_path):
    """不猜测未解析的名称或循环常量，保留其他可用端点。

    Args:
        tmp_path: 临时项目。
    """
    (tmp_path / "app.yml").write_text("spring.application.name: server")
    (tmp_path / "Controller.java").write_text("""
        @RestController class Controller {
            static final String LOOP = LOOP;
            @GetMapping({"/ok", UNKNOWN}) void ok() {}
            @GetMapping(LOOP) void invalid() {}
            @GetMapping("${missing}") void unresolved() {}
        }
        """)
    result = spring(
        tmp_path,
        {"Controller.java": "java"},
        {"contract": {"services": {".": "app.yml"}}},
        tmp_path,
    )
    assert result["status"] == "error"
    assert len(result["unparsed"]) == 3
    assert [e["path"] for e in result["endpoints"]] == ["/ok"]


def test_invalid_config(tmp_path):
    """拒绝无效清单、循环引用和动态表达式。

    Args:
        tmp_path: 临时项目。
    """
    for value in ([], {"services": []}, {"services": {}, "bad": True}):
        with pytest.raises(CheckError):
            service_contract(tmp_path, {"contract": value})
    for text in ("${a}", "${b", "#{expr}", "${HOME}"):
        with pytest.raises(CheckError):
            expand(text, {"a": "${a}"})


def test_nacos_profile_isolation(tmp_path):
    """严格按 Data ID 选择配置，不使用相似前缀、错误环境或重名记录。

    Args:
        tmp_path: 模拟 SQL 导出所在目录。
    """
    path = tmp_path / "config.sql"
    path.write_text(
        "INSERT INTO config_info VALUES (1, 'file-data.yml', 'G', 'prefix: /other', 1);\n"
        "INSERT INTO config_info VALUES (2, 'file-dev.yml', 'G', 'file:\\n  prefix: /ok', 1);\n"
        "INSERT INTO config_info VALUES (3, 'file-prod.yml', 'G', 'prefix: /prod', 1);\n"
    )
    rows = list(nacos_documents(path))
    assert nacos_properties("file", {}, rows) == {}
    local = {
        "spring.config.import": "nacos:file-${spring.profiles.active}.yml",
        "spring.profiles.active": "dev",
    }
    assert nacos_properties("file", local, rows) == {"file.prefix": "/ok"}
    for bad in (rows * 2, [], [("file-dev.yml", "bad: [")], [("file-dev.yml", "[]")]):
        with pytest.raises(CheckError):
            nacos_properties("file", local, bad)
