PYTHON := .venv/bin/python

.PHONY: help install install-dev test test-quick lint format coverage clean docs pre-commit

# 默认目标
help:
	@echo "代码督导队 - 开发工具"
	@echo ""
	@echo "可用命令:"
	@echo "  make install         - 安装项目"
	@echo "  make install-dev     - 安装项目和开发工具"
	@echo "  make test            - 运行所有测试"
	@echo "  make test-quick      - 快速测试（仅关键路径）"
	@echo "  make lint            - 代码质量检查"
	@echo "  make format          - 自动格式化代码"
	@echo "  make coverage        - 生成覆盖率报告"
	@echo "  make clean           - 清理临时文件"
	@echo "  make docs            - 生成文档"
	@echo "  make pre-commit      - 安装 pre-commit hooks"
	@echo ""

# 安装依赖
install:
	pip install -e .

install-dev:
	python3 -m venv .venv
	.venv/bin/python -m pip install -e ".[dev]"
	.venv/bin/python -m pre_commit install

# 测试
test:
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest tests/ -v --tb=short

test-quick:
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest tests/ -k "not (slow or integration)" -q

# 代码风格检查和格式化
lint:
	@echo "🔍 Black 格式检查..."
	$(PYTHON) -m black --check src/ tests/ scripts/
	@echo "✓ Black 检查通过"
	@echo ""
	@echo "🔍 Ruff linting..."
	$(PYTHON) -m ruff check --isolated --no-fix --select F,E4,E7,E9,D200,D205,D209,D300,D405,D410,D411,D416 src/ tests/ scripts/
	@echo "✓ Ruff 检查通过"
	@echo ""
	@echo "🔍 mypy 类型检查..."
	$(PYTHON) -m mypy src/code_supervisor --ignore-missing-imports --no-error-summary
	@echo "✓ 类型检查完成"

format:
	@echo "✨ 格式化代码..."
	$(PYTHON) -m black src/ tests/ scripts/
	$(PYTHON) -m ruff check --isolated --fix --select F,E4,E7,E9,D200,D205,D209,D300,D405,D410,D411,D416 src/ tests/ scripts/
	@echo "✓ 代码格式化完成"

# 覆盖率
coverage:
	@echo "📊 生成覆盖率报告..."
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m coverage run --source=src/code_supervisor -m pytest tests/
	$(PYTHON) -m coverage html
	$(PYTHON) -m coverage report
	@echo ""
	@echo "✓ 覆盖率报告生成完成"
	@echo "  详细信息见: htmlcov/index.html"

# 清理
clean:
	@echo "🧹 清理临时文件..."
	rm -rf build/ dist/ *.egg-info
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	rm -rf htmlcov .coverage coverage.xml
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete
	@echo "✓ 清理完成"

# 文档
docs:
	@echo "📚 生成文档..."
	@echo "✓ 文档在 docs/ 目录中"

# Pre-commit hooks
pre-commit:
	@echo "🪝 安装 pre-commit hooks..."
	.venv/bin/python -m pre_commit install
	@echo "✓ Pre-commit hooks 已安装"

# CI 相关命令
ci-lint:
	$(PYTHON) -m black --check src/ tests/ scripts/ && $(PYTHON) -m ruff check --isolated --no-fix --select F,E4,E7,E9,D200,D205,D209,D300,D405,D410,D411,D416 src/ tests/ scripts/

ci-test:
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m coverage run --source=src/code_supervisor -m pytest tests/ -v
	$(PYTHON) -m coverage xml

# 开发便利
dev-setup: install-dev pre-commit
	@echo ""
	@echo "✅ 开发环境设置完成！"
	@echo ""
	@echo "下一步:"
	@echo "  1. 创建特性分支: git checkout -b feature/your-feature"
	@echo "  2. 修改代码并测试"
	@echo "  3. 运行检查: make lint"
	@echo "  4. 提交: git commit -m 'type: description'"
	@echo "  5. 推送并创建 PR"

# 快速检查（用于开发中）
quick-check: format lint test-quick
	@echo ""
	@echo "✅ 快速检查完成"
