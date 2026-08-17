#!/usr/bin/env python3
"""考公提分 CLI：资料导入、诊断、任务生成和复测记录。"""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "00_系统与用户" / "用户档案.json"
CONTRACT = ROOT / "00_系统与用户" / "学习合同.md"
QUESTION_DIR = ROOT / "04_题目训练库" / "结构化真题"
WRONG_DIR = ROOT / "04_题目训练库" / "错题"
RECORD_DIR = ROOT / "05_训练记录"
TASK_DIR = ROOT / "06_提分任务"
MOCK_DIR = ROOT / "07_模拟考试"
INBOX = ROOT / "01_待导入资料"
BANK_DIR = ROOT / "04_题目训练库" / "个性化题库"
SUBJECT_CONFIG_DIR = ROOT / "_meta" / "科目配置"

# 内置默认配置：_meta/科目配置/考公.json 缺失或损坏时的回退，保证零依赖克隆即用。
_DEFAULT_SUBJECT_CONFIG = {
    "exam_name": "公务员考试（行测）",
    "default_target_score": 70,
    "subjects": ["政治理论", "常识判断", "言语理解", "数量关系", "判断推理", "资料分析"],
    "subject_fallback_keywords": {
        "常识判断": ["常识", "地理", "历史", "物理", "化学", "生物", "文学", "科技"],
        "言语理解": ["言语", "逻辑填空", "阅读理解", "片段阅读", "主旨", "成语", "实词"],
        "数量关系": ["数量", "数学运算", "行程问题", "工程问题", "排列组合", "概率", "方程"],
        "判断推理": ["图形推理", "定义判断", "类比推理", "逻辑判断", "削弱", "加强", "前提"],
        "资料分析": ["资料分析", "增长率", "基期", "现期", "比重", "平均数", "同比", "环比"],
    },
    "knowledge_rules": {},
    "global_knowledge_rules": {},
}


def load_subject_config():
    """读取 _meta/科目配置/考公.json；失败回退内置默认。"""
    path = SUBJECT_CONFIG_DIR / "考公.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(config, dict) and config.get("subjects"):
            merged = dict(_DEFAULT_SUBJECT_CONFIG)
            merged.update(config)
            return merged
    except (OSError, ValueError):
        pass
    return dict(_DEFAULT_SUBJECT_CONFIG)


SUBJECT_CONFIG = load_subject_config()
KNOWLEDGE_RULES = SUBJECT_CONFIG["knowledge_rules"]
GLOBAL_KNOWLEDGE_RULES = SUBJECT_CONFIG["global_knowledge_rules"]


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_json(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def now():
    return datetime.now().isoformat(timespec="seconds")


def file_checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_within(path, directory):
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def subject_from_text(text):
    for s in SUBJECT_CONFIG["subjects"]:
        if s in text:
            return s
    for subject, keywords in SUBJECT_CONFIG.get("subject_fallback_keywords", {}).items():
        if any(kw in text for kw in keywords):
            return subject
    return "未分类"


def parse_questions(path):
    text = path.read_text(encoding="utf-8", errors="ignore")
    blocks = re.split(r"(?m)^##\s+", text)
    result = []
    # 资料分析"一拖五"：**材料:** 块作为共享材料，后续 ## 子题通过
    # 标题里的 (共用材料) 或紧邻关系引用；解析时把最近材料文本挂到子题上。
    last_material = None
    for index, block in enumerate(blocks[1:], 1):
        lines = block.splitlines()
        title = lines[0].strip() if lines else ""
        material_match = re.search(r"\*\*材料:\*\*\s*\n(.*?)(?=\n\n\*\*|\Z)", block, re.S)
        if material_match and "**题目:**" not in block:
            # 纯材料块：记录后供后续子题引用，直到下一个材料块或文件结束。
            last_material = material_match.group(1).strip()
            continue
        # 块内自带材料的（材料+题目同块）优先；否则继承最近的纯材料块。
        material = material_match.group(1).strip() if material_match else (last_material or "")
        question_match = re.search(r"\*\*题目:\*\*\s*\n(.*?)(?=\n\n\*\*选项:|\Z)", block, re.S)
        options = []
        for line in lines:
            match = re.match(r"-\s+\[([ xX])\]\s+([A-Z])\.\s+(.*)", line)
            if match:
                option_text = match.group(3).strip()
                options.append({
                    "id": match.group(2),
                    "text": option_text,
                    "correct": match.group(1).lower() == "x",
                    "user_selected": "❌ 我的答案" in option_text,
                })
        if not question_match and not options:
            continue
        source_subject = subject_from_text(path.name + " " + title + " " + block[:1200])
        source_key = hashlib.sha1(str(path.relative_to(ROOT)).encode("utf-8")).hexdigest()[:10]
        question_id = "Q-{}-{}".format(source_key, index)
        answers = [o["id"] for o in options if o["correct"]]
        user_answers = [o["id"] for o in options if o["user_selected"]]
        fingerprint_source = json.dumps(
            {"question": question_match.group(1).strip() if question_match else "", "options": [(o["id"], o["text"]) for o in options], "answers": answers, "material": material[:200]},
            ensure_ascii=False,
            sort_keys=True,
        )
        item = {
            "id": question_id,
            "fingerprint": hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest(),
            "source_file": str(path.relative_to(ROOT)),
            "source_checksum": file_checksum(path),
            "title": title,
            "subject": source_subject,
            "question": question_match.group(1).strip() if question_match else "",
            "options": options,
            "answers": answers,
            "user_answers": user_answers,
            "is_imported_mistake": ("错题" in path.name) or bool(user_answers and set(user_answers) != set(answers)),
            "material": material,
            "material_year": "待确认",
            "review_status": "待审核",
            "tags": [],
            "review_count": 0,
            "last_review": None,
            "next_review": date.today().isoformat(),
            "status": "unreviewed",
        }
        enrich_question(item)
        result.append(item)
    return result


def enrich_question(question):
    text = " ".join([question.get("title", ""), question.get("question", ""), question.get("material", "") or "", " ".join(o.get("text", "") for o in question.get("options", []))])
    if not question.get("question_type") or question["question_type"] == "未标注":
        question_type = re.search(r"(单选题|多选题|图形推理|资料分析)", question.get("title", "") + " " + question.get("subject", ""))
        question["question_type"] = question_type.group(1) if question_type else "未标注"
        if question.get("material") and question["question_type"] == "未标注":
            question["question_type"] = "资料分析"
    # A1：人工或 Agent 校正过的 knowledge_points 不被关键词匹配覆盖；
    # 只在缺失或仍为默认占位时才用关键词规则填充。
    existing_points = question.get("knowledge_points") or []
    is_default = not existing_points or existing_points == ["待标注"]
    if is_default:
        subject_rules = KNOWLEDGE_RULES.get(question.get("subject"), {})
        points = [point for point, keywords in subject_rules.items() if any(keyword in text for keyword in keywords)]
        points.extend(point for point, keywords in GLOBAL_KNOWLEDGE_RULES.items() if any(keyword in text for keyword in keywords))
        question["knowledge_points"] = points or ["待标注"]
    return question


def cmd_init(args):
    profile = load_json(PROFILE, {})
    profile.update({
        "exam": SUBJECT_CONFIG["exam_name"],
        "exam_date": args.exam_date or profile.get("exam_date", ""),
        "target_score": args.target_score if args.target_score is not None else profile.get("target_score", SUBJECT_CONFIG["default_target_score"]),
        "daily_minutes": args.daily_minutes if args.daily_minutes is not None else profile.get("daily_minutes", 120),
        "created_at": profile.get("created_at", now()),
        "updated_at": now(),
    })
    write_json(PROFILE, profile)
    CONTRACT.write_text(
        "# 学习合同\n\n"
        f"- 目标考试：{profile['exam']}\n"
        f"- 考试日期：{profile['exam_date'] or '待填写'}\n"
        f"- 目标分数：{profile['target_score']} 分\n"
        f"- 每日可用时间：{profile['daily_minutes']} 分钟\n\n"
        "## 执行规则\n\n"
        "1. 以真题、复测正确率和模拟成绩作为反馈。\n"
        "2. 原始资料只读，AI 生成内容须标注来源并审核。\n"
        "3. 每日只执行收益最高的有限任务，计划可根据作答数据重排。\n",
        encoding="utf-8",
    )
    print(json.dumps(profile, ensure_ascii=False, indent=2))


def cmd_import(args):
    source = Path(args.path).expanduser().resolve()
    if not source.exists():
        raise SystemExit("路径不存在: {}".format(source))
    files = [source] if source.is_file() else [p for p in source.rglob("*") if p.is_file()]
    copied = 0
    parsed = 0
    for file_path in files:
        if is_within(file_path, INBOX):
            target = file_path
        else:
            target_dir = INBOX / ("题库" if file_path.suffix.lower() in {".md", ".txt", ".json", ".csv"} else "其他")
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / file_path.name
            if target.exists() and file_checksum(target) != file_checksum(file_path):
                target = target_dir / (file_path.stem + "_" + file_checksum(file_path)[:10] + file_path.suffix)
            if not target.exists():
                shutil.copy2(file_path, target)
                copied += 1
        if target.suffix.lower() == ".md":
            output = QUESTION_DIR / (target.stem + ".json")
            existing = load_json(output, [])
            checksum = file_checksum(target)
            if existing and all(question.get("source_checksum") == checksum for question in existing):
                parsed += len(existing)
                continue
            questions = parse_questions(target)
            if questions:
                write_json(output, questions)
                parsed += len(questions)
    print("新增 {} 个文件，解析题目 {} 道。".format(copied, parsed))


def question_files():
    return sorted(QUESTION_DIR.glob("*.json"))


def consolidate_wrong_dir():
    """A5：把 04_题目训练库/错题/ 下未固化的 Markdown 一次性固化为结构化 json。

    以源文件 checksum 判断是否已固化；固化后错题 md 不再被每次实时解析，
    复测状态直接存在结构化 json 里，单一数据源。
    """
    consolidated = 0
    for path in sorted(WRONG_DIR.glob("*.md")):
        source_stem = path.stem
        output = QUESTION_DIR / "错题_{}.json".format(source_stem)
        existing = load_json(output, [])
        checksum = file_checksum(path)
        if existing and all(question.get("source_checksum") == checksum for question in existing):
            continue
        questions = parse_questions(path)
        # 保留已固化的复测状态（review_count/next_review 等）
        if existing:
            persisted = {q.get("id"): q for q in existing}
            for question in questions:
                prior = persisted.get(question["id"])
                if prior:
                    for key in ("review_count", "last_review", "next_review", "status", "knowledge_points"):
                        if prior.get(key) is not None:
                            question[key] = prior[key]
        if questions:
            write_json(output, questions)
            consolidated += 1
    return consolidated


def all_questions():
    # A5：错题 md 首次（或源文件变更后）固化进结构化 json，之后单一数据源。
    consolidate_wrong_dir()
    result = []
    for path in question_files():
        value = load_json(path, [])
        if isinstance(value, list):
            for question in value:
                enrich_question(question)
            result.extend(value)
    unique = {}
    for question in result:
        key = question.get("fingerprint") or question["id"]
        if key not in unique:
            unique[key] = question
    return list(unique.values())


def cmd_inspect(args):
    files = [p for p in INBOX.rglob("*") if p.is_file()]
    questions = all_questions()
    subjects = {}
    for question in questions:
        subjects[question["subject"]] = subjects.get(question["subject"], 0) + 1
    print("待导入文件: {}".format(len(files)))
    print("可训练题目: {}".format(len(questions)))
    for subject, count in sorted(subjects.items()):
        print("- {}: {} 道".format(subject, count))


def cmd_index(args):
    """将已确认的 Markdown 题目建立本地结构化索引。"""
    sources = list((ROOT / "02_原始资料库").rglob("*.md"))
    total = 0
    files = 0
    for source in sources:
        questions = parse_questions(source)
        if not questions:
            continue
        source_key = hashlib.sha1(str(source.relative_to(ROOT)).encode("utf-8")).hexdigest()[:10]
        write_json(QUESTION_DIR / (source.stem + "_" + source_key + ".json"), questions)
        files += 1
        total += len(questions)
    print("已索引 {} 个文件，共 {} 道题目。".format(files, total))


def cmd_diagnose(args):
    questions = all_questions()
    records = load_json(RECORD_DIR / "作答记录.json", [])
    by_subject = {}
    for q in questions:
        by_subject.setdefault(q["subject"], {"total": 0, "wrong": 0})["total"] += 1
    for record in records:
        if record.get("result") == "wrong":
            subject = record.get("subject", "未分类")
            by_subject.setdefault(subject, {"total": 0, "wrong": 0})["wrong"] += 1
    diagnosis = {"generated_at": now(), "question_count": len(questions), "subjects": by_subject}
    write_json(RECORD_DIR / "诊断结果.json", diagnosis)
    print(json.dumps(diagnosis, ensure_ascii=False, indent=2))


def cmd_error_analysis(args):
    questions = {q["id"]: q for q in all_questions()}
    records = load_json(RECORD_DIR / "作答记录.json", [])
    groups = defaultdict(lambda: {"count": 0, "question_ids": [], "subjects": Counter(), "types": Counter()})
    recorded_ids = {record.get("question_id") for record in records}

    def add_record(record):
        if record.get("result") != "wrong" and record.get("confidence") != "low":
            return
        question = questions.get(record.get("question_id"), {})
        reason = record.get("reason") or "未标注错因"
        for point in question.get("knowledge_points", ["待标注"]):
            key = (reason, point)
            group = groups[key]
            group["count"] += 1
            group["question_ids"].append(record.get("question_id"))
            group["subjects"][question.get("subject", record.get("subject", "未分类"))] += 1
            group["types"][question.get("question_type", "未标注")] += 1

    for record in records:
        add_record(record)
    for question in questions.values():
        if question.get("is_imported_mistake") and question["id"] not in recorded_ids:
            add_record({
                "question_id": question["id"],
                "subject": question["subject"],
                "result": "wrong",
                "confidence": "medium",
                "reason": "导入历史错题，待标注错因",
            })
    analysis = []
    for (reason, point), value in sorted(groups.items(), key=lambda item: item[1]["count"], reverse=True):
        analysis.append({"reason": reason, "knowledge_point": point, "count": value["count"], "question_ids": value["question_ids"], "subjects": dict(value["subjects"]), "question_types": dict(value["types"])})
    output = RECORD_DIR / "错误分析.json"
    write_json(output, {"generated_at": now(), "groups": analysis})
    print(json.dumps({"group_count": len(analysis), "output": str(output.relative_to(ROOT))}, ensure_ascii=False, indent=2))


def cmd_build_bank(args):
    questions = all_questions()
    records = load_json(RECORD_DIR / "作答记录.json", [])
    wrong_ids = {r.get("question_id") for r in records if r.get("result") == "wrong"}
    wrong_ids.update(q["id"] for q in questions if q.get("is_imported_mistake"))
    error_rows = load_json(RECORD_DIR / "错误分析.json", {}).get("groups", [])
    priority_points = [row["knowledge_point"] for row in error_rows for _ in range(max(1, row["count"]))]
    point_rank = Counter(priority_points)
    candidates = []
    for question in questions:
        if question.get("id") in wrong_ids:
            continue
        points = [point for point in question.get("knowledge_points", ["待标注"]) if point != "待标注"]
        score = max((point_rank.get(point, 0) for point in points), default=0)
        if score:
            candidates.append((score, question))
    candidates.sort(key=lambda item: (-item[0], item[1].get("id", "")))
    selected = [{**question, "bank_reason": "针对错误知识点：{}".format("、".join(question.get("knowledge_points", []))), "priority_score": score} for score, question in candidates[:args.limit]]
    BANK_DIR.mkdir(parents=True, exist_ok=True)
    output = BANK_DIR / (date.today().isoformat() + ".json")
    write_json(output, selected)
    print(json.dumps({"question_count": len(selected), "output": str(output.relative_to(ROOT))}, ensure_ascii=False, indent=2))


def study_phase(exam_date, today=None):
    """B3：按剩余天数返回备考阶段。

    >90 天 基础；30-90 天 强化；<30 天 冲刺；无日期或已过期返回 None。
    """
    if not exam_date:
        return None
    today = today or date.today()
    try:
        target = date.fromisoformat(str(exam_date))
    except ValueError:
        return None
    days = (target - today).days
    if days < 0:
        return None
    if days > 90:
        return "基础"
    if days >= 30:
        return "强化"
    return "冲刺"


def cmd_plan(args):
    profile = load_json(PROFILE, {})
    minutes = int(profile.get("daily_minutes", 120))
    phase = study_phase(profile.get("exam_date"))
    errors = load_json(RECORD_DIR / "错误分析.json", {}).get("groups", [])
    bank = load_json(BANK_DIR / (date.today().isoformat() + ".json"), [])
    mocks = load_json(MOCK_DIR / "模拟记录.json", [])
    tasks = []
    if phase == "基础":
        # 基础期：方法学习和新题优先，错误专项限量。
        tasks.append({"type": "foundation", "reason": "基础期：优先建方法和考点卡", "estimated_minutes": max(30, minutes // 2), "acceptance": "每学完一个考点建卡并做 5 道对应新题"})
        for row in errors[:1]:
            tasks.append({"type": "error_attack", "reason": row["reason"], "knowledge_point": row["knowledge_point"], "question_ids": row["question_ids"], "estimated_minutes": 15, "acceptance": "主动回忆 + 原题重做"})
    elif phase == "冲刺":
        # 冲刺期：模考和到期复测优先，新学习让位。
        tasks.append({"type": "mock", "reason": "冲刺期：按考试时间整卷模考", "estimated_minutes": max(90, minutes), "acceptance": "记录总分和分模块成绩，当天复盘超时模块"})
        due_count = len([q for q in all_questions() if q.get("next_review") and q["next_review"] <= date.today().isoformat()])
        if due_count:
            tasks.append({"type": "review_due", "reason": "冲刺期：到期错题清零（{} 道到期）".format(due_count), "estimated_minutes": min(40, due_count * 3), "acceptance": "到期题全部过一遍，错误的当天再排"})
    else:
        # 强化期（或未设置日期）：错误专项优先，再做针对性题库。
        for row in errors[: max(1, args.limit // 2)]:
            tasks.append({"type": "error_attack", "reason": row["reason"], "knowledge_point": row["knowledge_point"], "question_ids": row["question_ids"], "estimated_minutes": 15, "acceptance": "主动回忆 + 原题重做 + 隔日复测"})
        if bank:
            tasks.append({"type": "personalized_bank", "question_ids": [q["id"] for q in bank[:args.limit]], "estimated_minutes": min(30, minutes // 3), "acceptance": "完成后记录正确率、耗时和信心"})
    output = TASK_DIR / "本周计划" / (date.today().isoformat() + ".json")
    write_json(output, {"generated_at": now(), "phase": phase or "未设置考试日期，按强化期处理", "daily_minutes": minutes, "strategy": "阶段：基础建方法 / 强化攻错误 / 冲刺保状态，依据新记录重新生成", "tasks": tasks})
    print(json.dumps({"task_count": len(tasks), "phase": phase, "output": str(output.relative_to(ROOT))}, ensure_ascii=False, indent=2))


def question_year(question):
    match = re.search(r"(?:19|20)\d{2}", question.get("source_file", ""))
    return int(match.group(0)) if match else None


def cmd_analyze(args):
    # A3：基于已标注 knowledge_points 统计知识点×年份分布；
    # 取代旧的子串频次伪分析（其输出为噪声，不可用于预测）。
    questions = all_questions()
    years = sorted({question_year(q) for q in questions if question_year(q)})
    selected_years = years[-args.years:]
    recent = [q for q in questions if question_year(q) in selected_years]
    subject_year = Counter((q["subject"], question_year(q)) for q in recent)
    point_year = Counter()
    point_questions = defaultdict(list)
    untagged = 0
    for question in recent:
        points = [p for p in question.get("knowledge_points", []) if p != "待标注"]
        if not points:
            untagged += 1
        for point in points:
            point_year[(question["subject"], point)] += 1
            point_questions[(question["subject"], point)].append(question["id"])
    candidates = {
        subject: [
            {"knowledge_point": point, "question_count": count, "question_ids": point_questions[(subject, point)]}
            for (subj, point), count in sorted(point_year.items(), key=lambda kv: (-kv[1], kv[0])) if subj == subject
        ]
        for (subject, _point), _count in point_year.items()
    }
    report = {
        "generated_at": now(),
        "method": "统计已标注知识点 × 年份的题量分布；知识点标注质量决定分析质量，未标注题目不参与",
        "years": selected_years,
        "question_count": len(recent),
        "untagged_count": untagged,
        "subject_year_count": {"{}-{}".format(subject, year): count for (subject, year), count in subject_year.items()},
        "knowledge_point_distribution": candidates,
    }
    output = ROOT / "03_考点知识库" / "考点索引" / "近十年真题分析.json"
    write_json(output, report)
    markdown = ["# 近十年真题分析", "", "> 基于已标注知识点的频次分布，反映题量结构；不代表押题结论。", "", "## 覆盖年份", "", ", ".join(map(str, selected_years)), "", "## 题量分布（按知识点）", ""]
    for subject in sorted(candidates):
        markdown.append("### {}".format(subject))
        for item in candidates[subject]:
            markdown.append("- {}：{} 道题".format(item["knowledge_point"], item["question_count"]))
        markdown.append("")
    if untagged:
        markdown.append("> 另有 {} 道题未标注知识点，未参与统计。".format(untagged))
    (output.with_suffix(".md")).write_text("\n".join(markdown) + "\n", encoding="utf-8")
    print(json.dumps({"years": selected_years, "question_count": len(recent), "untagged": untagged, "output": str(output.relative_to(ROOT))}, ensure_ascii=False, indent=2))
def cmd_error_attack(args):
    analysis = load_json(RECORD_DIR / "错误分析.json", {}).get("groups", [])
    if not analysis:
        cmd_error_analysis(args)
        analysis = load_json(RECORD_DIR / "错误分析.json", {}).get("groups", [])
    tasks = [{"type": "error_attack", "reason": row["reason"], "knowledge_point": row["knowledge_point"], "question_types": row.get("question_types", {}), "question_ids": row["question_ids"], "count": row["count"], "actions": ["先口述规则和成立条件", "再重做原题", "隔日完成同构变体", "三次独立答对后降级"]} for row in analysis]
    # B1：模考模块数据联动——最弱模块生成专项任务，排在实际错题之后。
    mocks = load_json(MOCK_DIR / "模拟记录.json", [])
    for weak in weakest_modules(mocks):
        tasks.append({
            "type": "module_attack",
            "module": weak["module"],
            "reason": "模考正确率最低模块（{}/{}, {}）".format(weak["correct"], weak["total"], weak["accuracy"]),
            "question_ids": [],
            "count": weak["total"] - weak["correct"],
            "actions": ["重做该模块近期错题", "口述该模块高频考点方法", "限时一组（10 题）验证正确率"],
        })
    output = TASK_DIR / "补洞任务" / (date.today().isoformat() + "-错误专项.json")
    write_json(output, {"generated_at": now(), "tasks": tasks})
    print(json.dumps({"task_count": len(tasks), "output": str(output.relative_to(ROOT))}, ensure_ascii=False, indent=2))


def cmd_today(args):
    questions = all_questions()
    profile = load_json(PROFILE, {})
    budget = int(profile.get("daily_minutes", 120))
    records = load_json(RECORD_DIR / "作答记录.json", [])
    # A2：排序依据——错误次数降序（最危险优先），再按上次复习距今越久优先。
    wrong_count = Counter(r.get("question_id") for r in records if r.get("result") == "wrong")
    due = [q for q in questions if q.get("next_review") and q["next_review"] <= date.today().isoformat()]
    due.sort(key=lambda q: (-wrong_count.get(q["id"], 0), q.get("last_review") or ""))
    limit = max(1, min(20, getattr(args, "limit", 8)))
    tasks = []
    used = 0
    for q in due:
        if len(tasks) >= limit or used + 3 > budget:
            break
        tasks.append({"type": "review_question", "question_id": q["id"], "subject": q["subject"], "wrong_count": wrong_count.get(q["id"], 0), "reason": "错题或到期复测", "estimated_minutes": 3})
        used += 3
    if not tasks:
        tasks = [{"type": "diagnostic", "reason": "暂无复测数据，先完成摸底题", "estimated_minutes": 20}]
    output = TASK_DIR / "今日任务" / (date.today().isoformat() + ".json")
    write_json(output, {"date": date.today().isoformat(), "daily_minutes": budget, "planned_minutes": sum(t["estimated_minutes"] for t in tasks), "tasks": tasks})
    print(json.dumps({"date": date.today().isoformat(), "tasks": tasks}, ensure_ascii=False, indent=2))


def record_review(question_id, result, seconds=0, confidence="medium", reason="",
                  source_type="original", training_stage="original_review",
                  independent=True, looked_at_explanation=False):
    """记录一次作答并更新复测排期；供 CLI 与 Web 共用。失败返回 {"ok": False, "error"}。"""
    questions = {q["id"]: q for q in all_questions()}
    question = questions.get(question_id)
    if not question:
        return {"ok": False, "error": "找不到题目: {}".format(question_id)}
    previous_records = load_json(RECORD_DIR / "作答记录.json", [])
    prior_issue = question.get("is_imported_mistake", False) or any(
        row.get("question_id") == question_id
        and (row.get("result") == "wrong" or row.get("confidence") in {"low", "guess"})
        for row in previous_records
    )
    record = {
        "time": now(),
        "question_id": question_id,
        "subject": question["subject"],
        "result": result,
        "seconds": seconds,
        "confidence": confidence,
        "reason": reason,
        "source_type": source_type,
        "training_stage": training_stage,
        "knowledge_points": question.get("knowledge_points", []),
        "independent": independent,
        "looked_at_explanation": looked_at_explanation,
    }
    records = previous_records
    records.append(record)
    write_json(RECORD_DIR / "作答记录.json", records)
    question["review_count"] = question.get("review_count", 0) + 1
    question["last_review"] = date.today().isoformat()
    if result == "skip":
        # 战略性放弃：会做但按配速主动跳过。不是错误，不进错因分析，
        # 但保持短期复测（次日），并在状态里保留放弃标记供策略复盘。
        question["next_review"] = (date.today() + timedelta(days=1)).isoformat()
        question["status"] = "strategic_skip"
    elif result == "correct" and confidence == "high" and independent and not prior_issue:
        question["next_review"] = None
        question["status"] = "correct_once"
    else:
        interval = 1 if result == "wrong" or confidence in {"low", "guess"} else min(14, 2 ** question["review_count"])
        question["next_review"] = (date.today() + timedelta(days=interval)).isoformat()
        question["status"] = "mastered" if result == "correct" and interval >= 4 else "reviewing"
    updated = False
    for json_file in question_files():
        items = load_json(json_file, [])
        changed = False
        for item in items:
            if item.get("id") == question["id"]:
                item.update(question)
                changed = True
        if changed:
            write_json(json_file, items)
            updated = True
    if not updated:
        # A5 固化后所有题目都应在结构化 json 里；到这说明数据被手工移动过。
        return {"ok": False, "error": "题目不在任何结构化文件中: {}（请重新导入源文件）".format(question_id)}
    return {"ok": True, "question_id": question_id, "next_review": question["next_review"], "status": question["status"]}


def cmd_review(args):
    outcome = record_review(
        args.question_id, args.result, args.seconds, args.confidence, args.reason,
        args.source_type, args.training_stage, args.independent, args.looked_at_explanation,
    )
    if not outcome["ok"]:
        raise SystemExit(outcome["error"])
    print("已记录 {}，下次复测：{}".format(args.question_id, outcome["next_review"]))


MODULE_OVERTIME_RATIO = 1.5  # 超过目标配速 1.5 倍视为超时题


def module_pacing(records):
    """B2：按模块统计平均耗时、超时题占比和战略放弃数。

    目标秒数来自用户档案 module_targets（由问诊或模考数据设定）；
    未设置时该模块只报告实际值。样本 < 5 不给出比例，避免误导。
    """
    targets = load_json(PROFILE, {}).get("module_targets", {})
    by_module = defaultdict(list)
    for row in records:
        module = row.get("subject") or row.get("module")
        seconds = row.get("seconds")
        if module and isinstance(seconds, (int, float)) and seconds > 0:
            by_module[module].append(row)
    result = {}
    for module, rows in sorted(by_module.items()):
        seconds = [row["seconds"] for row in rows]
        entry = {
            "attempts": len(rows),
            "average_seconds": round(sum(seconds) / len(seconds), 2),
            "skip_count": sum(row.get("result") == "skip" for row in rows),
        }
        target = targets.get(module)
        if isinstance(target, (int, float)) and target > 0 and len(rows) >= 5:
            overtime = sum(s > target * MODULE_OVERTIME_RATIO for s in seconds)
            entry["target_seconds"] = target
            entry["overtime_ratio"] = round(overtime / len(rows), 4)
        result[module] = entry
    return result


def cmd_metrics(args):
    records = load_json(RECORD_DIR / "作答记录.json", [])
    prior_wrong = set()
    remedial = []
    for row in records:
        question_id = row.get("question_id")
        if question_id in prior_wrong:
            remedial.append(row)
        if row.get("result") == "wrong":
            prior_wrong.add(question_id)
    variant = [row for row in records if row.get("source_type") == "variant" and row.get("independent")]
    correct = [row for row in records if row.get("result") == "correct"]
    timed = [row for row in records if isinstance(row.get("seconds"), (int, float)) and row.get("seconds", 0) > 0]
    guessed = [row for row in correct if row.get("confidence") in {"low", "guess"} or row.get("reason") == "猜的"]
    def rate(numerator, denominator):
        return round(numerator / denominator, 4) if denominator else None
    mocks = load_json(MOCK_DIR / "模拟记录.json", [])
    comparable = [row for row in mocks if isinstance(row.get("score"), (int, float))]
    simulation_change = round(comparable[-1]["score"] - comparable[-2]["score"], 2) if len(comparable) >= 2 else None
    report = {
        "generated_at": now(),
        "sample_counts": {
            "all_attempts": len(records),
            "remedial_attempts": len(remedial),
            "variant_attempts": len(variant),
            "timed_attempts": len(timed),
        },
        "high_frequency_mistake_retest_accuracy": rate(sum(row.get("result") == "correct" for row in remedial), len(remedial)),
        "unseen_variant_accuracy": rate(sum(row.get("result") == "correct" for row in variant), len(variant)),
        "average_seconds": round(sum(row["seconds"] for row in timed) / len(timed), 2) if timed else None,
        "correct_but_low_confidence_ratio": rate(len(guessed), len(correct)),
        "simulation_score_change": simulation_change,
        # B2：按模块分组的配速统计；全局平均耗时对不同模块不可比，无参考价值。
        "module_pacing": module_pacing(records),
        "notes": ["复测正确率只统计某题首次错误之后的作答。", "任何指标样本不足时都不能视为提分证据。", "module_pacing 的目标秒数来自档案 module_targets；未设置的模块只报告实际耗时。"],
    }
    output = RECORD_DIR / "提分指标.json"
    write_json(output, report)
    print(json.dumps({"output": str(output.relative_to(ROOT)), "metrics": report}, ensure_ascii=False, indent=2))


def cmd_mock_record(args):
    path = MOCK_DIR / "模拟记录.json"
    records = load_json(path, [])
    module_stats = {}
    if args.module_stats:
        try:
            module_stats = json.loads(args.module_stats)
        except ValueError:
            raise SystemExit("--module-stats 不是合法 JSON")
    record = {
        "date": args.date or date.today().isoformat(),
        "score": args.score,
        "total_questions": args.total_questions,
        "seconds": args.seconds,
        "source": args.source,
        "notes": args.notes,
        "module_stats": module_stats,
    }
    records.append(record)
    write_json(path, records)
    print(json.dumps(record, ensure_ascii=False, indent=2))


def weakest_modules(records, top=2):
    """从最近一次带模块数据的模考中找出正确率最低的模块。

    返回 [{"module", "accuracy", "total", "correct"}]，按正确率升序；
    无模块数据时返回空列表。
    """
    for record in reversed(records):
        stats = record.get("module_stats") or {}
        if not stats:
            continue
        ranked = []
        for module, row in stats.items():
            total = row.get("total")
            correct = row.get("correct")
            if not isinstance(total, (int, float)) or total <= 0 or not isinstance(correct, (int, float)):
                continue
            ranked.append({"module": module, "accuracy": round(correct / total, 4), "total": int(total), "correct": int(correct)})
        ranked.sort(key=lambda item: item["accuracy"])
        return ranked[:top]
    return []


def cmd_cloud(args):
    script = Path(__file__).with_name("kuake_materials.py")
    command = [sys.executable, str(script), args.cloud_command]
    if args.cloud_command == "list":
        command.append(args.remote_path)
    else:
        command.extend([args.remote_path, args.local_path])
    raise SystemExit(subprocess.run(command, cwd=str(ROOT), check=False).returncode)


def cmd_ui(args):
    server = Path(__file__).with_name("web") / "server.py"
    if not server.exists():
        raise SystemExit("缺少 Web 组件，请更新仓库。")
    try:
        import flask  # noqa: F401
    except ImportError:
        raise SystemExit(
            "Web 工作台需要 Flask：\n"
            "    pip3 install -r 09_导入与处理工具/web/requirements.txt\n"
            "（核心 CLI 功能仍零依赖，不受影响）"
        )
    raise SystemExit(subprocess.run(
        [sys.executable, str(server), "--host", args.host, "--port", str(args.port)],
        cwd=str(ROOT), check=False).returncode)


def build_parser():
    parser = argparse.ArgumentParser(prog="kaogong", description="考公提分 CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="建立或更新用户档案")
    init.add_argument("--exam-date")
    init.add_argument("--target-score", type=int)
    init.add_argument("--daily-minutes", type=int)
    init.set_defaults(func=cmd_init)
    imp = sub.add_parser("import", help="导入用户资料并尝试解析 Markdown 题目")
    imp.add_argument("path")
    imp.set_defaults(func=cmd_import)
    ui = sub.add_parser("ui", help="启动本地 Web 工作台")
    ui.add_argument("--host", default="127.0.0.1")
    ui.add_argument("--port", type=int, default=7800)
    ui.set_defaults(func=cmd_ui)
    for name, func, help_text in [("inspect", cmd_inspect, "检查导入和题目状态"), ("index", cmd_index, "为已确认资料建立题目索引"), ("analyze", cmd_analyze, "分析近十年真题并生成预测候选"), ("diagnose", cmd_diagnose, "生成分科诊断"), ("error-analysis", cmd_error_analysis, "分析错误知识点和题型"), ("build-bank", cmd_build_bank, "生成个人专项题库"), ("error-attack", cmd_error_attack, "生成错误专项突击任务"), ("plan", cmd_plan, "根据错误和题库生成迭代计划"), ("today", cmd_today, "生成今日提分任务"), ("metrics", cmd_metrics, "生成提分指标周报")]:
        item = sub.add_parser(name, help=help_text)
        if name == "analyze":
            item.add_argument("--years", type=int, default=10)
        if name == "build-bank":
            item.add_argument("--limit", type=int, default=30)
        if name == "plan":
            item.add_argument("--limit", type=int, default=6)
        if name == "today":
            item.add_argument("--limit", type=int, default=8)
        item.set_defaults(func=func)
    mock = sub.add_parser("mock-record", help="记录一次模拟考试结果")
    mock.add_argument("--score", type=float, required=True)
    mock.add_argument("--total-questions", type=int, default=0)
    mock.add_argument("--seconds", type=int, default=0)
    mock.add_argument("--date")
    mock.add_argument("--source", default="")
    mock.add_argument("--notes", default="")
    mock.add_argument("--module-stats", default="",
                      help='各模块题数与正确数 JSON，如 \'{"言语理解": {"total": 40, "correct": 32}}\'')
    mock.set_defaults(func=cmd_mock_record)
    review = sub.add_parser("review", help="记录一次题目复测")
    review.add_argument("question_id")
    review.add_argument("--result", choices=["correct", "wrong", "skip"], required=True)
    review.add_argument("--seconds", type=int, default=0)
    review.add_argument("--confidence", choices=["low", "medium", "high", "guess"], default="medium")
    review.add_argument("--reason", default="")
    review.add_argument("--source-type", choices=["original", "variant", "recall"], default="original")
    review.add_argument("--training-stage", default="original_review")
    review.add_argument("--independent", action=argparse.BooleanOptionalAction, default=True)
    review.add_argument("--looked-at-explanation", action="store_true")
    review.set_defaults(func=cmd_review)
    cloud = sub.add_parser("cloud", help="通过 kuake 列出或下载待导入资料")
    cloud_sub = cloud.add_subparsers(dest="cloud_command", required=True)
    listing = cloud_sub.add_parser("list", help="列出夸克云盘目录")
    listing.add_argument("remote_path", nargs="?", default="/")
    listing.set_defaults(func=cmd_cloud)
    download = cloud_sub.add_parser("download", help="下载到 01_待导入资料")
    download.add_argument("remote_path")
    download.add_argument("local_path")
    download.set_defaults(func=cmd_cloud)
    return parser


if __name__ == "__main__":
    parsed = build_parser().parse_args()
    parsed.func(parsed)
