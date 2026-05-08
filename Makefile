BASE_URL ?= https://support.ptc.com/help/windchill/r12.1.2.0/zh_CN/
VERSION  ?= r12.1.2.0
LANG     ?= zh_CN
DB       := data/$(VERSION)/$(LANG)/windchill.db

HOST ?= 127.0.0.1
PORT ?= 8000

.PHONY: install crawl index markdown serve all clean help

help:
	@echo "Windchill MCP Server - 数据管线与服务命令"
	@echo ""
	@echo "  make install        # 安装 Python 依赖"
	@echo "  make crawl          # 阶段1：下载 TOC + HTML + 图片"
	@echo "  make index          # 阶段2：构建 SQLite FTS5 索引"
	@echo "  make markdown       # 阶段3：生成 4 种 Markdown 视图"
	@echo "  make serve          # 启动 MCP Server"
	@echo "  make all            # crawl + index + markdown"
	@echo ""
	@echo "变量:"
	@echo "  BASE_URL = $(BASE_URL)"
	@echo "  DB       = $(DB)"
	@echo "  HOST     = $(HOST)"
	@echo "  PORT     = $(PORT)"
	@echo ""
	@echo "示例:"
	@echo "  make crawl BASE_URL=https://support.ptc.com/help/windchill/r13.1.2.0/en/"
	@echo "  make serve PORT=9000"

install:
	pip install -e .

crawl:
	python -m scripts.crawler --base-url $(BASE_URL)

index:
	python -m scripts.build_index --base-url $(BASE_URL)

markdown:
	python -m scripts.build_markdown --base-url $(BASE_URL)

all: crawl index markdown

serve:
	python -m server --db $(DB) --host $(HOST) --port $(PORT)

clean:
	rm -rf data/$(VERSION)/$(LANG)/markdown data/$(VERSION)/$(LANG)/windchill.db
