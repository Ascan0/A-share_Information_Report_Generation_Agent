import sys
import os
import re
import time
import json
import signal
import argparse
import hashlib
from pathlib import Path
from datetime import datetime, timedelta

# 添加src目录到路径
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from src.main import ResearchReportGenerator
from src.settings import AppSettings
from src.workflow_state import atomic_write_json
from dotenv import load_dotenv

# 全局变量用于退出
should_exit = False


def signal_handler(signum, frame):
    """处理中断信号"""
    global should_exit
    print("\n\n收到中断信号，正在安全退出...")
    should_exit = True


def load_failed_stocks(data_dir):
    """加载失败股票列表"""
    failed_file = os.path.join(data_dir, 'failed_stocks.json')
    if os.path.exists(failed_file):
        with open(failed_file, 'r', encoding='utf-8') as f:
            records = json.load(f)
        if not isinstance(records, dict) or any(
            not isinstance(item, dict) or type(item.get("count")) is not int
            or not isinstance(item.get("errors"), list) for item in records.values()
        ):
            raise ValueError("失败记录格式无效")
        return records
    return {}


def save_failed_stocks(data_dir, failed_stocks):
    """保存失败股票列表"""
    failed_file = os.path.join(data_dir, 'failed_stocks.json')
    try:
        atomic_write_json(failed_file, failed_stocks)
    except Exception as e:
        print(f"警告：保存失败股票列表时出错: {e}")


def load_progress(data_dir):
    """加载进度"""
    progress_file = os.path.join(data_dir, 'progress.json')
    if os.path.exists(progress_file):
        try:
            with open(progress_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
    return {'current_index': 0}


def save_progress(data_dir, current_index, batch_id):
    """保存进度"""
    progress_file = os.path.join(data_dir, 'progress.json')
    try:
        atomic_write_json(progress_file, {'current_index': current_index, 'batch_id': batch_id})
    except Exception as e:
        print(f"警告：保存进度时出错: {e}")


def get_generated_files(output_dir):
    """获取已生成的文件列表"""
    try:
        if os.path.exists(output_dir):
            return set([f.replace('.docx', '') for f in os.listdir(output_dir) if f.endswith('.docx')])
    except OSError:
        pass
    return set()


def get_stock_name_improved(fetcher, stock_code, max_retries=3):
    """
    改进的股票名称获取方法
    使用多种方式尝试获取公司名称
    """
    for attempt in range(max_retries):
        try:
            # 方法1：从get_stock_list获取
            stock_list = fetcher.get_stock_list()
            if stock_list is not None and not stock_list.empty:
                match = stock_list[stock_list['code'] == stock_code]
                if not match.empty:
                    name = match.iloc[0]['name']
                    if name and name != stock_code:
                        return str(name)

            # 方法2：从get_stock_basic_info获取
            stock_info = fetcher.get_stock_basic_info(stock_code)
            if stock_info and 'individual_info' in stock_info:
                individual_info = stock_info['individual_info']
                if 'items' in individual_info and isinstance(individual_info['items'], dict):
                    for key in ('股票简称', '名称', '股票名称'):
                        name = individual_info['items'].get(key)
                        if name:
                            return str(name)

                items = individual_info.get('item', [])
                values = individual_info.get('value', [])
                # 查找'股票简称'对应的值
                for i, item in enumerate(items):
                    if '股票简称' in str(item) or '名称' in str(item):
                        if i < len(values) and values[i]:
                            return str(values[i])
                # 备用：取第三个值
                if len(values) > 2:
                    return str(values[2])

        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1)
                continue
            else:
                print(f"  获取股票名称失败: {e}")

    # 如果所有方法都失败，返回股票代码
    return stock_code


def parse_args():
    """解析批量生成参数"""
    parser = argparse.ArgumentParser(description="A股研究报告批量生成")
    parser.add_argument("--stock-file", default=None, help="股票代码文件，默认 data/stocks_code.txt")
    parser.add_argument("--output-dir", default=None, help="报告输出目录，默认 output/")
    parser.add_argument("--limit", type=int, default=None, help="本次最多处理多少只股票")
    parser.add_argument("--start-from", default=None, help="从指定股票代码开始处理")
    parser.add_argument("--retry-failed", action="store_true", help="重新尝试已失败3次以上的股票")
    parser.add_argument("--only-failed", action="store_true", help="只处理当前清单中的失败项，忽略次数和普通批次进度")
    parser.add_argument("--dry-run", action="store_true", help="不调用模型 API，用模拟内容验证流程")
    parser.add_argument("--no-rag", action="store_true", help="禁用本地知识库检索")
    parser.add_argument("--knowledge-base", default=None, help="知识库目录，默认 knowledge_base/")
    parser.add_argument("--rag-top-k", type=int, default=6, help="RAG最多注入的资料片段数")
    parser.add_argument("--offline-fixtures", default=None,
                        help="从目录中的 <股票代码>.json 读取标准化数据，不访问行情API")
    parser.add_argument("--state-dir", default=None,
                        help="进度、失败记录和工作流缓存目录，默认 data/")
    return parser.parse_args()


def main():
    global should_exit
    should_exit = False
    args = parse_args()

    # 注册信号处理器
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # 加载环境变量
    config_dir = os.path.join(os.path.dirname(__file__), 'config')
    env_file = os.path.join(config_dir, '.env')
    load_dotenv(env_file)

    settings = AppSettings.from_env()
    api_key = settings.llm_api_key
    if not api_key and not args.dry_run:
        print("错误：未找到 LLM_API_KEY 或 DASHSCOPE_API_KEY，请检查config/.env文件")
        return 1
    if args.dry_run and not api_key:
        api_key = "dry-run"

    # 读取股票列表
    print("\n正在读取股票列表...")
    project_data_dir = os.path.join(os.path.dirname(__file__), 'data')
    mode = "preview" if args.dry_run else "offline" if args.offline_fixtures else ""
    data_dir = args.state_dir or os.path.join(project_data_dir, mode)
    output_dir = args.output_dir or os.path.join(os.path.dirname(__file__), "output", mode)
    os.makedirs(data_dir, exist_ok=True)
    stock_file = args.stock_file or os.path.join(project_data_dir, 'stocks_code.txt')

    if not os.path.exists(stock_file):
        print(f"错误：找不到股票列表文件 {stock_file}")
        return 1

    with open(stock_file, 'r', encoding='utf-8-sig') as f:
        lines = f.readlines()

    # 过滤出股票代码（跳过注释行）
    stock_list = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith('#')]
    if not stock_list:
        print("错误：股票列表为空，请在 data/stocks_code.txt 中添加6位股票代码")
        return 1

    invalid_codes = [code for code in stock_list if not re.fullmatch(r"[0-9]{6}", code)]
    if invalid_codes:
        print(f"错误：股票代码格式无效: {', '.join(invalid_codes[:10])}")
        return 1

    # 加载失败股票记录
    try:
        failed_stocks = load_failed_stocks(data_dir)
    except (OSError, ValueError) as exc:
        print(f"无法读取失败记录，请检查 {data_dir}/failed_stocks.json：{exc}")
        return 1
    if failed_stocks:
        print(f"\n已加载 {len(failed_stocks)} 条失败记录")

    unique_codes = list(dict.fromkeys(stock_list))
    if len(stock_list) != len(unique_codes):
        print(f"重复代码已去重：{len(stock_list) - len(unique_codes)} 条")
    stock_list = unique_codes
    if args.only_failed:
        stock_list = [code for code in stock_list if code in failed_stocks]
        if not stock_list:
            print("当前清单中没有待重试的失败项，保留上次批次清单")
            return 0

    batch_id = hashlib.sha256(json.dumps([
        stock_list, os.path.realpath(output_dir), args.dry_run,
        os.path.realpath(args.offline_fixtures) if args.offline_fixtures else None,
    ]).encode()).hexdigest()
    progress = load_progress(data_dir)
    start_index = 0
    if not args.only_failed and isinstance(progress, dict) and progress.get("batch_id") == batch_id:
        saved_index = progress.get("current_index")
        if type(saved_index) is int and 0 <= saved_index < len(stock_list):
            start_index = saved_index

    if args.start_from:
        if args.start_from not in stock_list:
            print(f"错误：--start-from 指定的股票代码不在列表中: {args.start_from}")
            return 1
        start_index = stock_list.index(args.start_from)

    if start_index > 0:
        print(f"从第 {start_index + 1} 个股票继续...")

    end_index = len(stock_list)
    if args.limit is not None:
        if args.limit <= 0:
            print("错误：--limit 必须大于0")
            return 1
        end_index = min(start_index + args.limit, len(stock_list))

    # 初始化生成器
    print("=" * 60)
    print("A股研究报告批量生成系统 - 增强版")
    print("=" * 60)
    print(f"启动时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    print("\n正在初始化...")
    generator = ResearchReportGenerator(
        api_key=api_key,
        knowledge_base_dir=args.knowledge_base,
        rag_enabled=not args.no_rag,
        rag_top_k=args.rag_top_k,
        dry_run=args.dry_run,
        settings=settings,
        offline_fixture_dir=args.offline_fixtures,
        state_dir=data_dir,
    )

    # 获取已生成的文件
    os.makedirs(output_dir, exist_ok=True)
    print(f"已发现 {len(get_generated_files(output_dir))} 个已生成文件，将自动跳过")

    # 设置输出目录
    current_stock_list = stock_list[start_index:end_index]
    print(f"\n待生成股票数: {len(current_stock_list)}")
    print(f"从: {current_stock_list[0] if current_stock_list else 'N/A'}")
    print(f"到: {current_stock_list[-1] if current_stock_list else 'N/A'}")
    print(f"输出目录: {output_dir}")
    if args.dry_run:
        print("运行模式: dry-run（不调用模型 API）")

    # 开始批量生成
    print("\n开始批量生成报告...")
    print("=" * 60)

    success_count = 0
    fail_count = 0
    skip_count = 0
    start_time = time.time()

    # 跳过连续失败的阈值
    MAX_CONTINUOUS_FAILURES = 5
    continuous_failures = 0

    results = []

    def checkpoint(next_index):
        if not args.only_failed:
            save_progress(data_dir, next_index, batch_id)

    for i in range(start_index, end_index):
        if should_exit:
            print("\n收到退出信号，保存进度后退出...")
            checkpoint(i)
            save_failed_stocks(data_dir, failed_stocks)
            break

        stock_code = stock_list[i]
        stock_start_time = time.time()

        # 检查是否已失败太多次
        if stock_code in failed_stocks:
            failed_attempts = failed_stocks[stock_code].get('count', 1)
            if failed_attempts >= 3 and not (args.retry_failed or args.only_failed):
                print(f"\n[{i+1}/{len(stock_list)}] 跳过 {stock_code}（已失败{failed_attempts}次）")
                skip_count += 1
                results.append({"code": stock_code, "status": "retry_limit"})
                checkpoint(i + 1)
                continue

        try:
            print(f"\n[{i+1}/{len(stock_list)}] 正在生成 {stock_code} 的报告...")

            # 获取股票名称
            if args.offline_fixtures:
                fixture_path = os.path.join(args.offline_fixtures, f"{stock_code}.json")
                try:
                    with open(fixture_path, 'r', encoding='utf-8') as fixture_file:
                        fixture = json.load(fixture_file)
                except (OSError, json.JSONDecodeError) as exc:
                    raise ValueError(f"无法读取离线样例 {stock_code}.json") from exc
                if fixture.get("symbol", stock_code) != stock_code:
                    raise ValueError("离线样例的股票代码与请求不匹配")
                stock_name = fixture.get("stock_name", stock_code)
            else:
                stock_name = generator.fetcher.get_stock_name(stock_code)
            print(f"  公司名称: {stock_name}")

            # 检查文件是否已存在
            clean_name = re.sub(r'[\\/*?:"<>|]', '', stock_name).strip()
            clean_name = clean_name or stock_code
            output_filename = f"{clean_name}.docx"
            output_path = os.path.join(output_dir, output_filename)

            # 如果文件已存在，跳过
            if os.path.exists(output_path):
                print(f"  [OK] 文件已存在，跳过: {output_filename}")
                skip_count += 1
                results.append({"code": stock_code, "status": "exists", "file": output_filename})
                checkpoint(i + 1)
                continue

            # 生成报告
            generator.generate_report(stock_code, output_path)
            results.append({"code": stock_code, "status": "generated", "file": output_filename})

            # 成功：从失败记录中移除
            if stock_code in failed_stocks:
                del failed_stocks[stock_code]
                save_failed_stocks(data_dir, failed_stocks)

            success_count += 1
            continuous_failures = 0
            stock_elapsed = time.time() - stock_start_time
            print(f"  [OK] 成功: {output_filename} (耗时: {stock_elapsed:.1f}秒)")

            # 保存进度
            checkpoint(i + 1)

            # 每10个显示详细进度
            if (i + 1) % 10 == 0:
                elapsed_total = time.time() - start_time
                avg_time = elapsed_total / (i + 1 - start_index)
                remaining = (end_index - i - 1) * avg_time
                eta = datetime.now() + timedelta(seconds=remaining)

                total_this_run = end_index - start_index
                print(f"\n--- 进度: {i+1-start_index}/{total_this_run} ({(i+1-start_index)/total_this_run*100:.1f}%) ---")
                print(f"成功: {success_count}, 失败: {fail_count}, 跳过: {skip_count}")
                print(f"平均耗时: {avg_time:.1f}秒/只")
                print(f"预计剩余: {remaining/3600:.1f}小时")
                print(f"预计完成: {eta.strftime('%Y-%m-%d %H:%M')}")
                print(f"速度: {3600/avg_time:.1f}只/小时")

            # 动态延迟
            if i < end_index - 1 and not (args.offline_fixtures and args.dry_run) and not should_exit:
                time.sleep(2)

        except Exception as e:
            fail_count += 1
            continuous_failures += 1
            error_msg = str(e)

            # 记录失败
            if stock_code not in failed_stocks:
                failed_stocks[stock_code] = {'count': 0, 'errors': []}
            failed_stocks[stock_code]['count'] += 1
            failed_stocks[stock_code]['errors'].append({
                'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'error': error_msg
            })

            print(f"  [FAIL] 失败: {error_msg}")

            results.append({"code": stock_code, "status": "failed"})
            save_failed_stocks(data_dir, failed_stocks)
            checkpoint(i + 1)
            if i < end_index - 1 and not (args.offline_fixtures and args.dry_run) and not should_exit:
                if continuous_failures >= MAX_CONTINUOUS_FAILURES:
                    print("连续失败，等待30秒后继续...")
                    time.sleep(30)
                    continuous_failures = 0
                else:
                    time.sleep(5)

    # 清除进度文件（任务完整跑完后）
    progress_file = os.path.join(data_dir, 'progress.json')
    if not args.only_failed and not should_exit and end_index >= len(stock_list) and os.path.exists(progress_file):
        try:
            os.remove(progress_file)
        except OSError as exc:
            print(f"无法清除进度文件：{exc}")

    summary = {
        "batch_id": batch_id, "dry_run": args.dry_run, "interrupted": should_exit,
        "scheduled": len(current_stock_list), "generated": success_count,
        "failed": fail_count, "skipped": skip_count, "results": results,
    }
    summary_file = Path(data_dir) / "last_batch.json"
    atomic_write_json(summary_file, summary)
    print(f"本批次清单：{summary_file}")

    # 最终统计
    total_time = time.time() - start_time
    processed = success_count + fail_count
    print("\n" + "=" * 60)
    print("批量生成已中断" if should_exit else "批量生成完成！")
    print("=" * 60)
    print(f"本批次计划: {len(current_stock_list)}，已处理: {len(results)}")
    print(f"成功: {success_count}")
    print(f"失败: {fail_count}")
    print(f"跳过: {skip_count}")
    if processed > 0:
        print(f"成功率: {success_count/processed*100:.2f}%")
    print(f"总耗时: {total_time/3600:.2f}小时")
    if processed > 0:
        print(f"平均速度: {processed/(total_time/3600):.1f}只/小时")
    print(f"结束时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"报告保存位置: {output_dir}")

    # 显示失败股票统计
    if failed_stocks:
        print(f"\n失败股票统计（共{len(failed_stocks)}只）：")
        for code, info in sorted(failed_stocks.items(), key=lambda x: x[1]['count'], reverse=True)[:10]:
            print(f"  {code}: 失败{info['count']}次")

    print("\n提示：添加 --only-failed 可只重试清单中的失败项")
    if should_exit:
        return 130
    return 1 if fail_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
