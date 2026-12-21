# 快速使用指南

## 1. 安装依赖

```bash
pip install -r requirements.txt
```

## 2. 配置 API Key

复制示例配置：

```bash
cp config/.env.example config/.env
```

编辑 `config/.env`，填入模型配置：

```text
LLM_PROVIDER=dashscope
LLM_API_KEY=你的DashScope API Key
LLM_MODEL=qwen-max
```

## 3. 准备股票列表

编辑 `data/stocks_code.txt`，每行一个 6 位股票代码：

```text
000001
600519
```

如果文件里没有有效代码，程序会直接退出并提示补充股票列表。

## 4. 运行

批量生成：

```bash
python batch_generate.py
```

先验证流程：

```bash
python batch_generate.py --dry-run --limit 1
```

生成单只股票：

```bash
python src/main.py 000001
```

单只股票 dry-run：

```bash
python src/main.py 000001 --dry-run
```

完全离线验证：

```bash
python batch_generate.py --dry-run --no-rag --limit 1 \
  --stock-file tests/fixtures/stocks.txt \
  --offline-fixtures tests/fixtures \
  --output-dir .test-output \
  --state-dir .test-state
```

`dry-run` 只跳过模型调用，默认仍会访问行情数据；配合 `--offline-fixtures` 才是完全离线运行。

## 输出位置

批量生成的报告保存在：

```text
output/
```

文件名使用公司简称，例如：

```text
平安银行.docx
贵州茅台.docx
```

## 断点续跑

程序运行时会自动写入：

- `data/progress.json`
- `data/failed_stocks.json`
- `data/workflow_states/`
- `data/workflow_cache/`

使用 `batch_generate.py` 时，每处理完一个代码保存一次位置。清单先按首次出现顺序去重。清单顺序、输出目录、试跑模式或样例目录改变时，从头检查。旧版无批次标识的进度也从头检查。已存在的同名报告会跳过，不判断时效或校验内容。刷新报告请使用新目录。

- `--only-failed` 只重跑清单和失败记录的交集，不受三次上限限制，不改变普通批次进度。无待处理项时保留上次清单。
- `--retry-failed` 按普通批次范围运行，允许重试已达到三次上限的股票。指定 `--start-from` 可以手动覆盖起点。
- 状态目录的 `last_batch.json` 记录每个代码的结果，包括生成成功（generated）、失败（failed）、同名文件已存在（exists）和超过重试上限（retry_limit）。
- `--dry-run` 默认在输出和状态目录下使用 `preview/`，仅指定样例目录则使用 `offline/`。显式目录优先。同一目录请勿并发写入。
- 章节缓存只在同一未完成任务、输入和模型配置匹配时复用。恢复可能沿用上次已清洗的数据。需要重新获取行情时，请同时换用新的状态目录和输出目录。

## 本地知识库

将 `.md` 或 `.txt` 资料放入：

```text
knowledge_base/raw/
```

系统会在生成报告时检索相关资料，并把资料片段注入报告生成提示词。

常用参数：

```bash
python batch_generate.py --rag-top-k 6
python batch_generate.py --no-rag
```

## 常用批处理参数

```bash
python batch_generate.py --limit 10
python batch_generate.py --start-from 600519
python batch_generate.py --only-failed
python batch_generate.py --retry-failed
python batch_generate.py --output-dir output/test
```

## 日志

日志保存在：

```text
logs/
```

查看最新日志：

```bash
tail -f logs/*.log
```
