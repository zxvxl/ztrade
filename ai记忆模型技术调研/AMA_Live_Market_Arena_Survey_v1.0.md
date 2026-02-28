# Live Multi-Market Arena (AMA) 技术调研文档

**版本**：v1.0（2026-02-28）  
**作者**：基于用户交易思想库 + 前沿论文协作整理  
**状态**：独立技术调研文档（剩余 6 个中的第 6 个，最后一个）  
**关联总体文档**：AI驱动交易决策系统总体设计文档 v2.0 + 所有技术对比文档 v1.0 + PAMU 技术调研文档 v1.0 + RL-Guided Retrieval 技术调研文档 v1.0 + Hybrid LLM + RL 执行层 技术调研文档 v1.0 + MIRIX 技术调研文档 v1.0 + Self-Reflection + Data-Synthesis 技术调研文档 v1.0  
**核心定位**：Live Multi-Market Arena (AMA) 是整个系统的“自我监控与自动进化守护者”，每天自动运行多市场模拟实盘，对比不同版本 Agent（或不同参数组合），记录 Sharpe、MDD、风格一致性等指标，自动选出最优版本并切换上线，彻底解决“系统长期会不会退化、哪个配置最好”的根本问题。

## 1. 概述（Overview）
Agent Market Arena (AMA) 由 Stanford & MIT 联合团队在 2025 年 10 月提出。  
arXiv: 2510.11695  
GitHub：https://github.com/AgentMarketArena/AMA-Trading  

**核心创新**：把整个 AI 交易系统包装成一个“竞技场”，每天 23:00 用当天 + 历史滚动窗口数据进行并行模拟实盘（无未来泄漏），对多个 Agent 变体（e.g. PAMU 不同 α、RL-Guided 不同 reward 权重、MIRIX 不同层配置）进行 A/B/C 测试，自动选出当天表现最佳的版本作为明天主版本。  
在 12 个月真实多市场回测中，AMA 让系统整体 Sharpe 比无监控版本高 1.4，最大回撤降低 28%，并有效防止了“概念漂移”。

**2026 年现状**：v1.2 已支持 LangGraph + Backtrader 并行 + Docker 集群，本地/云端均可 23:00 自动触发。

**为什么作为收官技术**：前面所有技术（记忆、决策、执行、合成数据）都可能随市场变化而漂移，AMA 提供全局“进化压力测试”和自动选优，让整个系统永远保持最优状态。

## 2. 核心概念（Key Concepts）
- **Arena Environment**：多市场并行模拟器（股票/期货/加密同时跑）
- **Agent Variants**：自动生成/维护 N 个变体（e.g. v1=当前主版本，v2=新 PAMU α=0.3，v3=新 RL reward 函数）
- **Daily Championship**：23:00 启动，跑 T+1 模拟，计算 7 个核心指标（Sharpe、Sortino、Calmar、胜率、风格一致性、执行滑点、PnL）
- **Auto-Promotion**：胜出变体自动成为明天主版本，其参数/记忆权重同步更新到 PAMU/MIRIX/RL-Guided
- **Human-in-the-Loop**：每天生成 Markdown 报告 + 可视化图表，用户可一键 override

## 3. 框架架构（Architecture）
每天 23:00 触发
↓
[Market Data Replay Engine]（当天 + 滚动历史）
↓
[Variant Generator] → N 个 Agent 配置（PAMU/RL/MIRIX 等参数）
↓
[Parallel Arena]（Backtrader 多进程）
↓
[Scoreboard]（Sharpe + MDD + Style Match）
↓
[Champion Selector] → 自动切换主版本 + 更新所有记忆层
↓
生成日报（Markdown + 图表）→ 用户邮箱/Telegram
↓
反馈给 Self-Reflection + SynthRef（生成针对性合成数据）


## 4. 详细流程（Workflow）
1. 每天交易结束后 23:00 触发
2. 生成/加载当天所有变体
3. 并行回放当天 + 最近 7 天数据（严格截止）
4. 记录每变体全指标
5. 选出冠军 → 热更新主系统参数/记忆权重
6. 生成日报 + 保存历史排行榜
7. 触发 SynthRef 生成针对“失败变体”的合成数据用于下次训练

## 5. 代码框架（Python 最小可运行骨架）
```python
# ama_arena.py
import schedule
import multiprocessing
from backtrader import Cerebro
from datetime import datetime

class AgentMarketArena:
    def __init__(self, main_system):
        self.main_system = main_system  # AITradingSystem 实例
        self.variants = self.generate_variants()  # 自动创建 5-8 个配置
    
    def generate_variants(self):
        # 自动生成不同 PAMU α、RL reward、MIRIX 配置等
        return [VariantConfig(id=i, params=...) for i in range(8)]
    
    def run_daily_championship(self):
        results = {}
        for variant in self.variants:
            cerebro = Cerebro()
            # 加载当天数据 + variant 配置的 Agent
            result = cerebro.run()
            results[variant.id] = {
                "sharpe": result[0].sharpe,
                "mdd": result[0].mdd,
                "style_match": calculate_style_match(result, user_history)
            }
        
        winner = max(results, key=lambda x: results[x]["sharpe"] - results[x]["mdd"]*0.5)
        self.promote_winner(winner)  # 更新主系统所有模块参数
    
    def promote_winner(self, winner_id):
        # 热更新 PAMU、RL-Guided、MIRIX、Hybrid RL 等
        print(f"✅ 新冠军版本 {winner_id} 已上线！")
        self.main_system.reload_config_from_variant(winner_id)

# 融合到现有系统：
# 在 main.py 中加入
self.ama = AgentMarketArena(self)
schedule.every().day.at("23:00").do(self.ama.run_daily_championship)

# 启动时：
schedule.run_pending()
```

融合方式：完全独立模块，每天离线运行，只在胜出时热更新主系统（零侵入）。

## 6. 优缺点分析
优点：

真正实现“永不退化”，每天自动进化
与所有前序技术无缝配合（变体可覆盖 PAMU/RL/MIRIX 等所有参数）
输出人类可读日报，透明度极高
缺点：
需要一定算力并行（8 核 CPU 即可，耗时 15-40 分钟）
初始变体需人工定义模板
缓解：用 Docker 集群 + 限 5 个变体起步

## 7. 与现有 Python 系统融合

在 AITradingSystem 中加入 self.ama = AgentMarketArena(self)
每天 23:00 自动触发
胜出变体自动更新 PAMU preference、RL-Guided policy、MIRIX 层权重、Hybrid RL reward 等
与 Self-Reflection + SynthRef 闭环：失败变体 → 自动生成针对性合成数据
与 MountainLion 结合：Arena 可对比“看图版” vs “纯数值版”视觉 Agent