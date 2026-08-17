# 匿名端到端示例

以下全是自制示例，不来自真题、题库或课程。

## 1. 导入后的题目

文件 `01_待导入资料/示例错题.md` 被解析为：

```json
{
  "id": "Q-demo-1",
  "subject": "数量关系",
  "knowledge_points": ["工程问题"],
  "is_imported_mistake": true,
  "review_status": "待审核"
}
```

## 2. 今日任务

```json
{
  "type": "review_question",
  "question_id": "Q-demo-1",
  "wrong_count": 3,
  "reason": "错题或到期复测",
  "estimated_minutes": 3
}
```

## 3. 对话训练

```text
AI：第 1 题 / 本轮 6 题 · 数量关系（目标 80s）。请回复 选项 + 信心 + 耗时秒数。
用户：B C 95
AI：答案错误。请选择错因：A 方法不会 B 概念混淆 C 计算失误 D 审题漏读。
用户：C
AI：先说出本题的方法套路（赋总量为公倍数），再重做原题；明天安排一题改数字的草稿变体。
```

战略放弃的对话：

```text
AI：第 5 题 / 本轮 6 题 · 数量关系（目标 80s）。
用户：S C 95
AI：已记录战略性放弃（耗时 95s，信心中）。复盘时会检验这道题跳得对不对。
```

## 4. 作答记录

```json
{
  "question_id": "Q-demo-1",
  "result": "wrong",
  "seconds": 95,
  "confidence": "low",
  "reason": "计算失误",
  "source_type": "original",
  "training_stage": "original_review",
  "independent": true
}
```

## 5. 模考与最弱模块

```bash
./kaogong mock-record --score 65 --total-questions 130 --seconds 7200 \
  --module-stats '{"言语理解": {"total": 40, "correct": 32}, "数量关系": {"total": 15, "correct": 6}}'
./kaogong error-attack
```

`error-attack` 输出的任务里自动包含：

```json
{
  "type": "module_attack",
  "module": "数量关系",
  "reason": "模考正确率最低模块（6/15, 0.4）"
}
```

错误、低信心猜对、战略放弃次日复测和历史错题进入强化与间隔复测；首次高信心独立答对的普通题只记录，不占用后续训练时间。
