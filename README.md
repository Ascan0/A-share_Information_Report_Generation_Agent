# A-Share Research · A 股研报生成工具

输入一组 A 股代码，批量生成 Word 研究报告。程序先核对财务数据的报告期，再检索本地资料并为引用片段编号，最后由大模型分章节撰写报告。任务中断后可以从已保存的阶段继续。

[离线体验](#离线体验) · [接入真实数据](#快速开始) · [本地知识库](#本地知识库) · [工作流](#工作流)

![A-Share Research 财务图表与研究报告](docs/design/cover.jpg)

> 本项目用于信息整理和工程实践，不构成投资建议。

## 离线体验

使用 Python 3.11 或 3.12，在仓库根目录运行以下命令。安装依赖后，示例读取[本地测试数据](A股报告生成系统/tests/fixtures/000001.json)，无需 API 密钥，也不会访问行情或模型服务。

```bash
cd A股报告生成系统
python -m pip install -r requirements.txt
python batch_generate.py --dry-run --no-rag --limit 1 \
  --stock-file tests/fixtures/stocks.txt \
  --offline-fixtures tests/fixtures \
  --output-dir .test-output \
  --state-dir .test-state
```

打开 `.test-output/平安银行.docx` 检查章节与排版。示例使用测试数据和模拟文本，仅用于验证流程。

## 快速开始

在 `A股报告生成系统/` 目录安装依赖后，首次运行请复制示例配置。已有 `config/.env` 时跳过复制。

```bash
cp config/.env.example config/.env
```

在 `config/.env` 中配置模型服务，在 `data/stocks_code.txt` 中每行填写一个六位股票代码。详见[配置指南](A股报告生成系统/QUICKSTART.md)。

```bash
# 先验证一只股票的数据获取和报告流程，跳过真实模型调用
python batch_generate.py --dry-run --limit 1

# 使用已配置的模型批量生成报告
python batch_generate.py
```

## 分批生成与失败恢复

在 `A股报告生成系统/` 下运行，批量任务请使用 `batch_generate.py`。

```bash
python batch_generate.py --limit 10
python batch_generate.py --only-failed
```

第一条命令按清单顺序处理至多 10 个不同代码，包含跳过项。再次执行可处理下一批。第二条只重试当前清单中记录为失败的代码，不挪动普通批次进度。已有同名 Word 文件仍会跳过。要生成新的报告，请使用新的输出目录。

| 参数 | 默认输出与状态目录 | 网络调用 |
| --- | --- | --- |
| 无 | `output/` 和 `data/` | 行情和模型 |
| `--dry-run` | `output/preview/` 和 `data/preview/` | 仍会请求行情 |
| 仅 `--offline-fixtures DIR` | `output/offline/` 和 `data/offline/` | 仍会请求模型 |
| 同时使用这两个参数 | `output/preview/` 和 `data/preview/` | 不请求行情或模型 |

显式指定的 `--output-dir` 和 `--state-dir` 优先。请为不同用途分配独立目录。每次有任务执行后，状态目录的 `last_batch.json` 会记录本批次逐项结果。它只保存最近一次批次。详见[续跑规则](A股报告生成系统/QUICKSTART.md#断点续跑)。

## 工作流

```text
股票代码 → 数据 Provider → 字段清洗/同报告期同比 → 质量门禁
        → RAG 检索与证据编号 → LLM Provider → Word 报告
        → 阶段状态、缓存、日志与失败记录
```

核心实现位于 `A股报告生成系统/`：

- `src/api_providers.py`：AkShare、标准 HTTP 数据接口、DashScope 与 OpenAI-compatible 模型接口
- `src/main.py`：单股研报工作流与阶段恢复
- `batch_generate.py`：批量调度、断点续跑和失败管理
- `src/data_quality.py`：关键数据门禁与降级状态
- `src/rag/`：带证据编号的轻量 TF-IDF 检索
- `src/report_generator.py`：跨平台字体配置和 Word 导出

## 可替换 API

模型服务支持：

- `LLM_PROVIDER=dashscope`
- `LLM_PROVIDER=openai_compatible`，配合 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`

行情与财务数据支持：

- `MARKET_DATA_PROVIDER=akshare`
- `MARKET_DATA_PROVIDER=http_json`，配合 `MARKET_DATA_BASE_URL` 和可配置接口路径

核心工作流只依赖统一 Provider 协议，后续替换 Tushare、Wind 或公司内部 API 时无需修改研报生成逻辑。具体字段契约见 `A股报告生成系统/PROJECT_INFO.md`。

## 本地知识库

项目支持轻量 RAG。将 `.md` 或 `.txt` 资料放入：

```text
A股报告生成系统/knowledge_base/raw/
```

运行生成时，系统会检索与股票名称、行业和主营业务相关的资料片段，并注入到报告生成提示词中。

## 文档

- `A股报告生成系统/PROJECT_INFO.md`：项目说明
- `A股报告生成系统/QUICKSTART.md`：快速使用指南

## 测试

```bash
cd A股报告生成系统
python -m unittest discover -s tests -v
```

GitHub Actions 会在 Python 3.11 和 3.12 上执行编译、单元测试与离线端到端测试。

