#!/usr/bin/env python3
"""pm-gate v4: public, zero-secret, cross-project hard-gate engine (Python 3 stdlib only).

Gate 1: Three Ps input completeness of a spec.
    P1 measurable success metric + how and when it is verified later + guardrail metric + out-of-scope list + stop-loss line.
    P2 restated goal + one of five product risk tiers; escalation tiers need decision-maker approval.
    P3 internal basis links exist, nothing in it is still unverified + a system impact table + Triangle Invalidation
    (hash lock next to the spec); a list of unknown risks. Escalation tiers also need a pre-mortem, the top three
    unknowns, two sourced outside practices and one pivot alternative. A new flow also needs a clickable prototype
    and a walked case.
Gate 2: project hygiene. Tracked .scratch/, real local user paths, broken markdown links
    (what a tool installed is skipped), AGENTS.md line limit (default 150), strict project.yaml schema.
Gate 3: delivery artifacts. Evidence for every claim, a gap statement, the closing numbers and the business chain;
    PM reports need the senior PM note, and an inline diagram when they are HTML. Plain wording is judged by the
    blind reviewer.
Gate 4: the project's error log (default docs/error-log.md). Every row is complete, and a category that
    happens again names an existing check file each time. Only the first time may be just recorded. With --diff-files,
    a repeat added by this change must name a check that the same change adds or edits.
Handoff (optional, --handoff): four-line whiteboard at the top of a ticket or handoff note, plus a staleness
    check against the newest comment date. Reads text only; never depends on tracker labels.
PR layer (optional, --diff-files / --pr-body / --pr-reviews): only changed specs and deliveries are checked, plus
    the lock of every spec that cites a changed file. A change to the gate settings needs decision-maker approval.
    gates.require_pr_spec / gates.require_pr_review make a spec and an independent review mandatory for the change,
    except for a small fix: declared in the PR text with a short acceptance card, and touching no spec, delivery or gate setting.
    A small fix never needs a spec. It needs no review only when it edits nothing but existing .md and .txt files.

The gates judge outputs only. They know nothing about which method, tool, or agent framework produced them.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import unicodedata
import urllib.parse
from pathlib import Path
from typing import Any, NamedTuple

LOW_RISK_TIERS = ("feasibility", "usability-routine")
ESCALATION_TIERS = ("usability-new-flow", "value", "viability-irreversible")
RISK_TIERS = LOW_RISK_TIERS + ESCALATION_TIERS

# check id -> (gate, 3P category). weekly_audit.py reads these ids from the JSONL log.
CHECKS: dict[str, tuple[str, str]] = {
    "GATE-A-MISSING-SPEC": ("1", "other"),
    "GATE-A-NO-METRIC": ("1", "P1"),
    "GATE-A-P1-NO-GUARDRAIL": ("1", "P1"),
    "GATE-A-P1-NO-BOUNDARY": ("1", "P1"),
    "GATE-A-P2-NO-RESTATED-GOAL": ("1", "P2"),
    "GATE-A-P2-NO-RISK-TIER": ("1", "P2"),
    "GATE-A-P2-NO-DECISION-APPROVAL": ("1", "P2"),
    "GATE-A-P3-NO-INTERNAL-BASIS": ("1", "P3-internal"),
    "GATE-A-P3-UNVERIFIED": ("1", "P3-internal"),
    "GATE-A-P3-NO-UNKNOWNS": ("1", "P3-internal"),
    "GATE-A-P3-PREMORTEM-INCOMPLETE": ("1", "P3-internal"),
    "GATE-A-TRIANGLE-INVALIDATED": ("1", "P3-internal"),
    "GATE-A-P3-EXTERNAL-INCOMPLETE": ("1", "P3-external"),
    "GATE-B-SCRATCH-TRACKED": ("2", "other"),
    "GATE-B-LOCAL-PATH": ("2", "other"),
    "GATE-B-BROKEN-LINK": ("2", "other"),
    "GATE-B-AGENTS-MD-TOO-LONG": ("2", "other"),
    "GATE-B-CONFIG-SCHEMA": ("2", "other"),
    "GATE-C-NO-BLIND-REVIEW": ("3", "report"),
    "GATE-C-SELF-REVIEW": ("3", "report"),
    "GATE-C-NO-EVIDENCE": ("3", "report"),
    "GATE-C-NO-GAP-STATEMENT": ("3", "report"),
    "GATE-C-CLOSING-INCOMPLETE": ("3", "report"),
    "GATE-C-NO-DIAGRAM": ("3", "report"),
    "GATE-C-NO-SENIOR-NOTE": ("3", "report"),
    "GATE-D-ERROR-LOG": ("4", "other"),
    "HANDOFF-INCOMPLETE": ("handoff", "other"),
    "HANDOFF-STALE": ("handoff", "other"),
}

# Ids that hold several different checks. The log says which of them caught something, so the weekly audit can judge each one.
CHECK_ITEMS: dict[str, tuple[str, ...]] = {
    "GATE-A-NO-METRIC": ("成功指標", "驗收時點"),
    "GATE-A-P1-NO-BOUNDARY": ("不做範圍", "止損線"),
    "GATE-A-P2-NO-DECISION-APPROVAL": ("規格的核准", "改把關設定的核准"),
    "GATE-A-P3-NO-INTERNAL-BASIS": ("依據連結", "依據文件存在", "系統現況衝擊表"),
    "GATE-A-TRIANGLE-INVALIDATED": ("依據已變動", "沒有鎖定檔"),
    "GATE-A-P3-PREMORTEM-INCOMPLETE": ("事前驗屍", "前三大未知", "可點擊雛形", "實際案例推演"),
    "GATE-A-P3-EXTERNAL-INCOMPLETE": ("外部對標", "換賽道替代方案"),
    "GATE-C-NO-BLIND-REVIEW": ("建置者", "目前版本的審查", "審查結論", "漏了、多了、不符", "獨立盲審者"),
    "GATE-C-SELF-REVIEW": ("同一個名稱", "同一家廠商"),
    "GATE-C-CLOSING-INCOMPLETE": ("結案數字", "設計條目對回目標句的比例", "商業回推鏈"),
    "GATE-D-ERROR-LOG": ("欄位沒填", "重複發生要有新檢查"),
    "HANDOFF-INCOMPLETE": ("狀態與時間", "其他三行"),
}

ACTIVE_EXTS = {".json", ".yaml", ".yml", ".sh", ".py", ".mjs", ".js", ".ts", ".tsx", ".md"}
IGNORED_PATH_PARTS = {".git", "node_modules", ".next", "dist", "build", "data", ".scratch", "_pm_playbook", "__pycache__"}
# A tool keeps its files in a hidden folder at the root of the project, whatever the tool is called.
# What it installed in skills/ must not be edited, so links there are not checked. Local paths there still are.
TOOL_SKILLS_RE = re.compile(r"\.[^/]+/skills/")
TOOL_WORKTREES_RE = re.compile(r"\.[^/]+/worktrees")  # separate checkouts
# Path patterns are assembled from pieces so this file passes its own local-path scan.
_WIN_DRIVE = "C" + ":" + r"\\"
# The lookbehind rejects relative paths and import aliases. It allows "/" before the match, so file:// URLs are still caught.
_PATH_START = r"(?<![A-Za-z0-9._@-])"
_PATH_END = r"(?:/|(?![A-Za-z0-9._-]))"
_CLOUD_ROOT = "/work" + "space" + _PATH_END
_SYNTHETIC_USER = r"(?:me|user|username|alice|bob|example|someone|x|tester|web_user)"
_WIN_USERS = r"[A-Za-z]:\\{1,2}Users\\{1,2}"
SYNTHETIC_LOCAL_PATH_RE = re.compile(
    r"(?:/(?:Users|home)/" + _SYNTHETIC_USER + _PATH_END + r"|" + _WIN_USERS + r"(?:" + _SYNTHETIC_USER + r"|data|a|public|default|你的\w*|使用者(?:名稱)?)(?![A-Za-z0-9._-]))",
    re.I,
)
_WIN_HOME = r"(?i:" + _WIN_USERS + r")\w[^\\\s\"'`<>|:*?，。、；）)]*"
# Pages of a website that start like a home folder or a cloud workspace. Anything that only a disk has (a dot folder, a file, a source folder) is not a page.
_LOCAL_ONLY = r"(?![^\s\"'`]*/(?:\.\w|(?:src|lib|bin|app|repos?|projects?|code|node_modules|dist|build|tmp|venv|desktop|documents|downloads)(?![\w-])|[^\s\"'`/]*\.[a-z0-9]{1,5}(?![\w.])))"
WEB_ROUTE_RE = re.compile(
    r"/(?:home|work" + r"space)/(?:(?:dashboard|billing|settings?|profile|accounts?|orders?|products?|cart|checkout|log(?:in|out)|sign(?:in|up)|register|search|about|contact|help"
    r"|pricing|plans?|news|blog|teams?|members?|reports?|analytics|overview|activity|notifications?|messages?|inbox|calendar|invoices?|payments?|customers?|subscriptions?"
    r"|permissions|roles|security|preferences|onboarding|welcome|explore|favorites|history|categories|integrations|tasks)(?![\w-])|[:\[{])" + _LOCAL_ONLY, re.I)
LOCAL_USE_RE = re.compile(r"(?:file://|\b(?:cd|ls|cp|mv|rm|cat|mkdir|open)\s+)$", re.I)  # right before a path: it is one on this disk
REAL_LOCAL_PATH_RE = re.compile(
    _PATH_START + r"(?:" + _WIN_HOME + r"|/Users/[A-Za-z0-9._-]+" + _PATH_END + r"|/home/[A-Za-z0-9._-]+" + _PATH_END
    + r"|" + _CLOUD_ROOT + r"|" + _WIN_DRIVE + r"[A-Za-z0-9._\\-]+)"
)
MD_HOME_PATH_RE = re.compile(_PATH_START + r"(?:" + _WIN_HOME + r"|/(?:Users|home)/[A-Za-z0-9._-]+" + _PATH_END + r"|" + _CLOUD_ROOT + r")")
MINIFIED_SUFFIXES = (".min.js", ".min.mjs")
MD_LINK_RE = re.compile(r"""\[[^\]]*\]\(([^)#\s]+)(?:#[^)]*?)?(?:\s+(?:"[^"]*"|'[^']*'|\([^)]*\)))?\s*\)""")  # with or without a title
URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
# A number with a unit, or a threshold. An ordinal ("第 1 個") or a label ("P1 項目") is not a quantity.
METRIC_RE = re.compile(r"(?<!第)(?<!第 )(?<![\dA-Za-z.])\d+(?:\.\d+)?\s*(?:[%％]|毫?秒|ms|分|小時|天|週|元|倍|次|件|項|筆|人|個|題|頁|張|步|回合|百分點|[千萬億名位家份條]|成(?!功|為|立|果)|USD|TWD|\$|台幣|公[斤里尺分克升噸]|[KMGT]B(?![a-z])"
                       r"|封(?![閉面鎖])|通(?![過知用路道訊行])|則(?![不會是要為無有])|組(?![合織長件成])|台(?![灣北中南東詞階])|字(?![段型母元典])|行(?![動銷程業為政事])|場(?![景地域合])"
                       r"|單(?![號位元一獨])|款(?![式項])|[箱盒輛趟隻杯桶塊欄種]|戶(?![外名])|票(?![選券])|班(?![級表])|篇(?!幅)|批(?![准次判量])|列(?![表出印入])|格(?![式局])|輪(?![班流])|間(?![隔接斷])|本(?![次身地來文])|包(?![含括裝])|星(?!期))"
                       r"|(?<![午上晨間天日晚早])(?<![午上晨間天日晚早] )(?<![第\d.])(?<!第 )\d+(?:\.\d+)?\s*點(?=以[上下內]|\W|$)(?!\s*\d)"
                       r"|(?<![月\d.])(?<!月 )\d+\s*日(?!前|起)|(?:<=|>=|[<>≤≥＜＞])\s*\d", re.I)
PLACEHOLDER_RE = re.compile(r"^\W*(?:無|沒有|none|n/?a|tbd|todo|待定|待補|待確認|尚未決定|pending)?\W*$", re.I)
# Text that starts by saying that it is not filled in yet. "待補貨訂單 0 件" and "尚未付款的訂單" are content, and so is a quoted 「待確認」.
_LEAD, _END = r"^(?:[^\w「『“\"`]|_)*(?:目前|現階段|暫時?)?", r"(?!\w|[./-]\w)"
_NOT_YET = r"(?:尚未|還沒有?)"
_DECIDE, _WRITE = r"(?:決定|確定|定案|想[到好過]?|討論)", r"(?:整理|填寫?|寫|補[充上齊]?(?![貨繳款件票])|規劃|安排|評估|[蒐收]集|釐清|找到?|提供)"
_CHECK, _NO_NOUN = r"(?:執行|測試?|驗證?|確認|查證?|完成|量測?|取得)", r"(?![^，,。；;\n]*的)"
# "之後補上", with or without "再" and an object. "之後補貨的訂單" and "之後補測 3 筆" are content.
_AFTER = r"(?:之後|稍後|日後|以後|晚[點些]|改天|容後|下[次週周])"
_FOR_LATER = (_AFTER + r"(?:會|要|再|另外?|統一|一併)*(?:補[充上齊](?!\s*\d)" + _NO_NOUN
              + rf"|(?:補[寫交件]?|填寫?|附上?|補?{_CHECK}|{_DECIDE}|{_WRITE})(?:資料|內容|說明|證據|佐證|紀錄|數[字據])*(?=\s*(?:[^\w\s]|$)))")
_STUB = (r"(?:待補(?:[充上件齊寫完]|資料|內容|說明|證據|紀錄|數[字據])*|待填寫?|待寫|tb[ad]|todo)(?:" + _END + r"|(?=下[次週周]|之後|稍後|由|請))"
         r"|" + _AFTER + r"再(?:補|寫|說|想|決定|定|討論|填|看|確認|整理|談|評估|研究|議|(?![購訪買回次度])\w{0,2}(?!\w))"
         rf"|{_FOR_LATER}|{_NOT_YET}(?:{_DECIDE}|{_WRITE})?{_END}")
_UNDECIDED = (rf"待(?:定|確認|決定|討論|整理){_END}|pending(?=\s*(?:[^\w\s]|$))|{_NOT_YET}(?:{_DECIDE}|{_WRITE}{_NO_NOUN}|{_CHECK}{_END}"
              r"|[^，,。；;的\n]{0,8}(?:要不要|是否|哪|什麼|怎麼|如何))")
OPEN_STUB_RE = re.compile(f"{_LEAD}(?:{_STUB})", re.I)  # where open questions belong, "尚未決定折扣上限" is an answer
STUB_RE = re.compile(f"{_LEAD}(?:{_STUB}|{_UNDECIDED})", re.I)
EVIDENCE_STUB_RE = re.compile(f"{_LEAD}(?:{_STUB}|{_UNDECIDED}|{_NOT_YET}{_CHECK}{_NO_NOUN})", re.I)
NOT_APPROVED_RE = re.compile(r"(尚未|未核准|待核准|待定|待確認|待補|pending|tbd|todo)", re.I)
# An approval is a name and a date, so any word of negation in it means that nobody approved.
REFUSED_RE = re.compile(r"[不未沒無免毋]|駁回|拒絕|否決|reject|refuse|denied|\b(?:not|no)\b", re.I)
DATE_RE = re.compile(r"(?<!\d)20\d{2}(?:[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)|\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)")
# What an approval says besides the name; whatever is left after removing it is the approver.
APPROVAL_WORDS_RE = re.compile(r"\d+\s*[年月日時分]|[\d\W_]|核准人|核准|核可|簽核|同意|批准|通過|日期|已|於|是|\b(?:approved|approval|by|on|date|yes|ok)\b", re.I)

# Field labels. Matching is by label only, so any authoring tool or template can satisfy the gates.
L_DEFINITION = r"成功的?定義|definition of success"  # also the name of the whole P1 section
L_METRIC = r"成功指標|主要指標|主指標|success metric|primary metric"
L_SUCCESS = L_DEFINITION + "|" + L_METRIC
L_GUARDRAIL = r"反指標|護欄指標|(?<!商業)護欄|(?<!business )guardrail|counter[- ]?metric"
L_SCOPE = r"不做範圍|不做的事|範圍外|out[- ]of[- ]scope|non[- ]goals?"
L_STOP = r"[停止]損|stop[- ]loss"
L_VERIFY = r"驗收時點|驗證時點|之後(?:怎麼|如何|用什麼)?驗證|when to verify|verify later"
# From the name of another P1 field to the end of the line: its numbers are not the success metric.
OTHER_P1_RE = re.compile(r"(?:^|[，,；;。（(])[\s>|*\-+\d.#]*(?:(?:LABELS)|[^:：|，,；;。（(\n]{0,16}?(?:(?:LABELS|回推鏈?)[^:：|\n]{0,24}|例外(?:情境|狀況|流程)?(?:[與和及或、][^:：|\n]{0,8}|處[理置])?[*_\s]*)[:：|]).*$"
                         .replace("LABELS", "|".join((L_GUARDRAIL, L_SCOPE, L_STOP, L_VERIFY))), re.I | re.M)
SUCCESS_LINE_RE = re.compile(r"^[\s>|*\-+\d.#]*([^:：|\n]{0,16}?(?:" + L_SUCCESS + r")[^:：|\n]{0,24}?)\**\s*[:：|]\s*(.*)$", re.I)
# "未達成功指標時" names a case and "成功指標的資料來源" a detail, not the metric.
CASE_NAME_RE = re.compile(r"(?:" + L_SUCCESS + r")(?:的(?!主要|成功)|資料|來源|算法|口徑|計算|量測方式)|(?:" + L_METRIC + r")(?:備註|說明|s?\s+(?:source|formula|calculation))|(?:未|沒有?|不|無法)能?[達到足]|低於|落在|如果|假如|若|[時後]候?[\s*]*$|\b(?:if|when|below|not met|missed)\b", re.I)
# A sub-heading, a table row or "name：value". The colon of a web address does not count, nor the half-width one of a time or a ratio.
FIELD_LINE_RE = re.compile(r"^\s*(?:\||#{1,6}\s)|：(?!//)|(?<!\d):(?!//)|:(?!\d|//)")
L_GOAL = r"目標重述|重述目標|restated goal|goal restatement|problem statement"
L_TIER = r"風險分級|風險等級|風險層級|risk[ _-]?tier"
L_APPROVAL = r"決策者核准|決策者核可|決策者簽核|decision[- ]maker approval|approved[- ]by"
# A line that has the label and a value. Only one that starts with the label, and does not go on to say how to write it, approves something.
APPROVAL_LINE_RE = re.compile(r"(?:" + L_APPROVAL + r")[^:：|\n]{0,24}[:：|]", re.I)
OWN_APPROVAL_RE = re.compile(r"[\s|*_`\-+\d.)#、一二三四五六七八九十]*(?:\[x\][\s*_]*)?(?:" + L_APPROVAL + r")(?![^:：|\n]*[:：|]?[^\w\n]*(?:格式|寫法|範例|寫成|例如))", re.I)
L_OVERRIDE = r"變更核心範圍|變更核心結構|覆寫核心|core[- ]scope[- ]override|schema[- ]override"
L_IMPACT = r"現況(?:的)?衝擊|系統(?:的)?衝擊|衝擊表|system impact|impact table"
L_EXTERNAL = r"外部基準|外部對標|外部背景|外部知識|external benchmark|external p3|outside[- ]in"
L_BUILDER = r"建置者|製作者|執行者|產出者|builder|built[- ]by|author[- ]model"
L_REVIEWER = r"盲審者|審查者|reviewer|reviewed[- ]by"  # the person; "獨立審查：看過首頁" describes the review
L_VERDICT = r"(?:獨立)?審查結論|review verdict"
REVIEW_LISTS = (("漏了", r"漏了|missing"), ("多了", r"多了|extra"), ("不符", r"不符|mismatch(?:es)?"))
L_EVIDENCE = r"證據|佐證|驗證結果|evidence|verification"
L_PROOF = r"證據|佐證|evidence"  # the column itself; "驗證結果：通過" next to it is a result, not evidence
L_CLAIM = r"聲明|\bclaims?\b"
L_UNKNOWNS = r"(?<!三大)(?<!3大)(?<!3 大)未知(?:的)?(?:風險|清單|事項|未知)|(?<!three )(?<!top 3 )unknowns?\b"
L_P3 = r"P3|背景知識|依據|\bbasis\b|" + L_EXTERNAL
L_PREMORTEM = r"事前驗屍|pre-?mortem"
L_TOP_THREE = r"[前三3]\s*大(?:的)?(?:未知|情境)|top[- ](?:three|3)"
L_PIVOT = (r"(?<![不無免未])(?<!沒有)(?<!不[用會必需想要再])(?<!不需要)(?<![不沒無未]打算)(?<![不沒無未]考慮)(?<![不沒無未]準備)(?<![不沒無未]計[畫劃])"
           r"(?<!沒有(?:打算|考慮|準備|計[畫劃]|必要))(?<![無沒]必要)(?<!不[會想要]再)換(?:個)?賽道|\bpivot\b")
L_PROTOTYPE = r"可點擊?(?:的)?(?:雛形|原型)|clickable prototype"
L_WALKTHROUGH = r"案例推演|case walk-?through"
L_CHAIN = r"商業回推鏈?|business chain"
L_SENIOR_NOTE = r"資深\s*(?:產品經理|PM)\s*會?\s*多看(?:的?一點)?|senior PM note"
# "沒有換賽道，沿用原方案" and "維持原方案" say that there is no alternative, unless the line goes on to give one. "沒有網路時改用電話下單" is one.
NO_PIVOT_RE = re.compile(r"^[\W\d]*(?:本案|本次|這次|目前|暫時?|我們|團隊|決定|應該)*(?:"
                         r"(?:沒有?|無|不|免|未)(?:需要?|用|必|會|打算|考慮|準備|計[畫劃]|想|要|再|有)*(?:替代|其他|必要|換(?:個)?賽道|\W|$)(?!.*(?:改[成用為採]|備案[是為：:]))"
                         r"|(?:仍然?|還是|就|先|繼續)*(?:維持|沿用|保持|照|按)著?(?:原|現|既有|目前)[有本來行在]?的?(?:替代)?(?:方案|做法|作法|案|計[畫劃]|方向|設計|流程|樣|狀)?(?:\W|$)(?!.*(?:改[成用為採]|備案[是為：:]|另外|但|加上)))", re.I)
PREMORTEM_ROLES = (
    ("一線反對者", r"一線(?:的)?反對|反對者|第一線|front[- ]?line|objector"),
    ("極端例外", r"極端(?:的)?(?:例外|情境|案例|狀況)|例外(?:情境|狀況)|edge[- ]case"),
    ("現況衝突", r"現況(?:的)?衝突|衝突|conflict"),
    ("商業護欄", r"商業(?:護欄|風險|底線)|護欄|business (?:guardrail|risk)|guardrail"),
)
TOP_THREE_PARTS = (
    ("案例", r"案例|\bcase\b"),
    ("不處理會怎樣", r"不處理(?:會怎樣|會|的後果)?|後果|if ignored|consequence"),
    ("選項", r"選項|\boptions?\b"),
    ("建議", r"建議|recommend(?:ation|ed)?"),
)
# The first column names its row, unless its header is one of the asked items.
FIRST_COLUMN_RE = re.compile("|".join((*(label for _, label in PREMORTEM_ROLES + TOP_THREE_PARTS), r"來源|出處|\bsource")), re.I)
CLOSING_NUMBERS = (  # (key in the event log, human name, label)
    ("confusion_count", "看不懂次數", r"看不懂(?:的)?次數|confusion count"),
    ("user_caught_count", "親自抓漏次數", r"抓漏(?:的)?次數|user[- ]caught count"),
    ("intervention_rounds", "介入回合數", r"介入(?:的)?回合數?|intervention rounds"),
    ("unclear_points", "沒講清楚的卡點數", r"卡點數|unclear points"),
)
TRACED_KEYS, L_TRACED = ("traced_items", "design_items"), r"設計條目(?:能|可以?)?對得?回(?:目標句?)?(?:的)?比例|design items traced(?: to the goal)?"
L_SIZE = r"變更大小|change size"
CARD_FIELDS = (("做了什麼", r"做了什麼|what changed"), ("怎麼確認", r"怎麼確認|how to check"))
# Labels that may be followed by fields of their own, without a heading or indentation.
L_PARENT = "|".join((L_PREMORTEM, L_TOP_THREE, L_EXTERNAL, L_WALKTHROUGH, L_CHAIN, L_SENIOR_NOTE))
PARENT_RE = re.compile(r"[^:：|]{0,16}?(?:" + L_PARENT + r")[^:：|]*[:：][*_\s]*", re.I)
ROLE_RE = re.compile("|".join(label for _, label in PREMORTEM_ROLES), re.I)
# The other fields. One of these right after an empty label means that the label was left empty.
OTHER_FIELD_RE = re.compile("|".join((
    L_SUCCESS, L_GUARDRAIL, L_SCOPE, L_STOP, L_VERIFY, L_GOAL, L_TIER, L_APPROVAL, L_OVERRIDE, L_IMPACT, L_P3, L_UNKNOWNS, L_PIVOT, L_PROTOTYPE, L_PARENT,
    L_BUILDER, L_REVIEWER, L_VERDICT, L_EVIDENCE, L_CLAIM, L_TRACED, L_SIZE, *(label for _, _, label in CLOSING_NUMBERS), *(label for _, label in CARD_FIELDS),
    r"缺口|\bgaps?\b|備註|附註|補充|其他|負責人|日期|\b(?:notes?|remarks?|owner|date)\b")), re.I)
SMALL_RE = re.compile(r"小修|small fix", re.I)  # the whole value, so "不是小修" does not count
# When: a date, a length of time, or before / after / at an event. "前後端", "即時" and "統一日期" are not times.
_COUNT = r"(?:\d{1,4}|[一二兩三四五六七八九十半]{1,4})\s*"
# "有空時" and "這個以後" name no event.
_NO_EVENT = r"(?<!有空)(?<!時間)(?<!必要)(?<!需要)(?<!方便)(?<!適當)(?<!合適)(?<!可以)(?<!可能)(?<!想到)"
WHEN_RE = re.compile(r"20\d{2}\s*(?:[-/.年]\s*\d)|\d{1,2}\s*月\s*\d|(?<![\d/.])(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])(?!\d|/|\s*(?:[的個人位筆件張]|會員|客戶|用戶|使用者|訂單))|" + _COUNT + r"個?(?:工作)?(?:天|日(?![期誌常])|週|周|星期|禮拜|月|季|年|小時|分鐘)"
                     r"|20\d{2}\s*年?\s*Q[1-4](?!\d)|(?<![a-z\d])Q[1-4]\s*(?:[初中底末前後內]|結束|開始)"
                     r"|(?:滿|累[積計])(?:[到達了]|[^，,。；;\d度意]{0,6})\s*\d[\d,]*\s*[百千萬]?\s*[筆件人位次單張份家個名場封通則票]"
                     r"|[月季年週周][底初中末]|[本這下次隔當首][一個]?(?:天|日(?![期誌常])|週|周|星期|月|季|年)|明[天年]|每\s*(?:隔\s*)?(?:" + _COUNT + r")?個?(?:天|日|週|周|月|季|年|次|小時|晚|早|逢|星期|禮拜)"
                     r"|\w{2}" + _NO_EVENT + r"(?:(?<![們家事人])(?<![這那此][個些項])[之以]後|(?<![前先最然往今事背隨之以落])後)(?![端台臺續者面勤方果])"
                     r"|\w{2}(?<![目以之先從眼])前(?![端台臺後者面往提述]|\s*(?:\d|[一二三幾]))|\w{2}" + _NO_EVENT + r"(?<![即及同隨臨有小當準暫平])時(?![間候段數效])"
                     r"|\b(?:after|before|when|every|within|once)\b|\bby\s+(?:\d|the end|next|q[1-4])|\d{1,4}\s*(?:days?|weeks?|months?|hours?)\b", re.I)
# Not decided yet: what is looked at, or how. "用完成率驗證後再決定要不要擴大" does say how; the decision comes after it.
_LATER = r"再(?:決定|想|討論)"
_FIGURE = r"(?:指標|數[字據]|資料|標準|方[式法]|時[間點])"
_HOW = (r"(?:(?:怎麼|如何|何時|什麼時候)\s*[去來]?(?:驗|看|量|測|查|確認|評估|判斷|衡量)|(?:什麼|哪一?[個些種項]?)\s*" + _FIGURE + r"|驗證?的?" + _FIGURE
        + r"|[看用驗測量]\s*什麼(?=[來去]?(?:驗|看|量|測)|再|後|[之以]後|\W|$))")
# What is looked at. Without it, a decision that comes later says nothing about how the result is verified.
_SEEN = (r"(?:(?:看|(?<![使費信適引應])用|比[對較]|統計|量測|衡量|驗證|檢查|抽查|追蹤|觀察|分析|核對|計算|[收蒐]集|訪談|詢問)\s*(?!情況|狀況|看|什麼|怎麼|如何|再|[之以]?後|完|過|的|著辦|需[要求])\w{2}"
         r"|率|[筆次件人張單票]數|滿意度|試[用點做]|實測|\d\s*[%％])")
UNDECIDED_RE = re.compile(r"(?:還沒|尚未)(?:決定|想|討論)|再說(?!明)|待定|待補|待確認|(?<![a-z])(?:tbd|todo)(?![a-z])"
                          rf"|{_LATER}[^，,。；;]{{0,30}}?{_HOW}|{_HOW}[^，,。；;]{{0,30}}{_LATER}"
                          rf"|\A(?![\s\S]*{_SEEN})[\s\S]*?(?:{_LATER}|[看視依](?:情況|狀況)|再看(?:看|著辦|\W|\Z))", re.I)
# What happens to a module, in the words people use, with nothing before it that leaves the answer open.
# "待付款" and "是否出貨" name a status or a rule; "待改" and "是否要改" leave it open.
_CHANGED = (r"(?:沿用|維持|不變|照舊|保留|共用|(?:不|不受|不會|無|沒有)影響|不動|[修更]?改|調整|新增|移除|刪除|擴充|重寫|取代|更新|變更|reused?|changed?|unaffected)")
_TO_DECIDE = r"(?:評估|決定|確認|確定|討論|釐清|盤點|研究|定案|想)"
_STATUS_NAME = r"(?!」?\w{0,3}(?:單|款|貨|客戶|會員|案件|名單|清單|狀態))"
_IMPACT_OPEN = (r"(?:可能|也許|或許|[視看依]情況|不一定|不確定|不知道|不清楚|未知|未定"
                rf"|待(?:改|定|議|補|查|驗證|{_TO_DECIDE}){_STATUS_NAME}|(?:尚未|還沒有?){_TO_DECIDE}{_STATUS_NAME}|(?:尚未|還沒有?)(?:定|改)"
                rf"|(?:是否|會不會|要不要)(?:需要?|要|會|能|可以?|應該?|受)*(?:{_CHANGED}|影響)|{_TO_DECIDE}(?:之)?後才?再(?:{_CHANGED}|{_TO_DECIDE})|{_TO_DECIDE}中|再{_TO_DECIDE}"
                rf"|(?<!\w)(?:之後|日後|以後|晚點)(?:會|才)?再)")
IMPACT_STATE_RE = re.compile(rf"(?:(?!{_IMPACT_OPEN}).)*?{_CHANGED}", re.I)
# The choices copied from the template instead of one answer.
IMPACT_CHOICES_RE = re.compile(r"(?:沿用|要改|不影響|reused?|changed?|unaffected)\s*[/／、或]\s*(?:沿用|要改|不影響|reused?|changed?|unaffected)", re.I)
NO_SYSTEM_RE = re.compile(r"^[ \t>|*\-+]*(?:[^:：|\n]{0,16}?(?:" + L_IMPACT + r")[^:：|\n]{0,16}[:：|])?[ \t*]*(?:不碰系統|no system change)[ \t*]*[:：，,|（(][ \t*]*(?:原因|理由)?[ \t:：*]*(.*)$", re.I | re.M)
UNVERIFIED_RE = re.compile(r"(?:未(?:經)?|待|還沒(?:有)?)(?:查證|確認|驗證|核實|查核)|(?<![等招接])待查(?![詢看閱收])|unverified|to be (?:confirmed|verified)|(?<![a-z])tbd(?![a-z])", re.I)
# "無" on its own is not an answer to "which risks are unknown"; what remains after this prefix is the reason.
NO_UNKNOWNS_RE = re.compile(r"^\W*(?:目前|現階段|暫時?|尚|應該|本案|本次|這次)*(?:無|沒有?|未(?=發現)|看不出|想不[到出]|none\b|n/?a\b)"
                            r"(?:任何|已知|未知|的|風險|發現|想到|看到|有|什麼|特別|特殊|重大|明顯|顯著|嚴重|太?大|其他|其它|額外|潛在|新|需?要注意|事項|問題|疑慮)*\W*(?:原因|理由|因為|reason|because)?\W*", re.I)
SOURCE_RE = re.compile(r"https?://\w|(?:來源|出處|\bsource)[^:：\n]{0,8}[:：][\s《〈「『【\[（(\"'`*]*(?!沒有|尚未|無(?:來源|資料|出處)?(?!\w)|[未待]\w{1,2}(?!\w)|(?:none|n/?a|tbd|todo)(?!\w))\w", re.I)
_SOURCE_LABEL = r"(?:來源|出處|\bsource)[^:：；\n]{0,8}[:：]"
PROTOTYPE_EXTS = {".html", ".htm", ".jsx", ".tsx", ".vue", ".svelte", ".fig", ".sketch", ".xd"}  # files that hold a screen, not settings or notes
GAP_RE = re.compile(r"缺口|未驗證|尚未驗證|未完成|未涵蓋|\bgaps?\b|unverified|not verified", re.I)
GAP_ITEM_RE = re.compile(r"[\s>*_+\-]*[^:：|\n]{0,8}?(?:" + GAP_RE.pattern + r")[^:：|\n]{0,8}[:：](.*)$", re.I)
CLAIM_RE = re.compile(r"全部完成|全部通過|全數通過|都沒問題|一切正常|沒有問題|all good|all done|all passed|\bLGTM\b|100\s*%\s*完成", re.I)
YES_RE = re.compile(r"^\W*(?:是(?!否)|(?:yes|true|y)\b)", re.I)
# The whole evidence cell. "原本未驗證的 3 筆已補測" says something, "尚未驗證" does not.
NO_EVIDENCE_RE = re.compile(r"\W*(?:(?:目前|暫時?|尚|還|仍)*(?:無|沒有?|未|待)(?:經|有)?(?:補[充上件齊]?|驗證?|測試?|實測|執行|查證?|確認|定|提供|附上?|完成)*(?:證據|佐證|資料|紀錄)*"
                            r"|(?:進行|處理|測試|驗證|執行)中|none|n/?a|tb[ad]|todo|pending|in progress|(?:un|not )(?:yet )?(?:verified|tested)|略)?\W*", re.I)
KIND_RE = re.compile(r"(?:類型|種類|類別|狀態|\b(?:type|kind|status))\W*$", re.I)  # a column that sorts the claims, not one that proves them
VERDICT_RE = re.compile(r"^(?:已?通過|已?完成|是|否|yes|no|ok|pass(?:ed)?|approved?|lgtm|done)$", re.I)
PR_NAME = "PR 說明"
SHOWN_HINT = "寫在引用或程式碼區塊裡的不算"
APPROVAL_HINT = f"只寫核准人與日期，含有「不、未、沒、無、免」這類否定字、駁回或待定都不算核准。{SHOWN_HINT}"
NAME_HINT = "寫人名或模型名稱與版本，不要放在括號裡，括號內的字不算名稱"
PASS_RE = re.compile(r"通過|pass(?:ed)?|approved?", re.I)  # the whole verdict, so "不通過" or "修好後通過" is not a pass
QUOTED_RE = re.compile(r"「[^」\n]*」|『[^』\n]*』|“[^”\n]*”|\"[^\"\n]*\"|`[^`\n]*`")
# Only the start of a line of a review says what it is: "漏了：" is a list of this round, "漏了（…）：" and "不符 1：" go back to a point of an earlier one.
REVIEW_LINE = r"(?:[^\w「『“‘\"'`]|[\d_])*(?:[一二三四五六七八九十]、\s*)?"
_POINT = r"(?:[#＃]\s*)?(?:第\s*)?(?:\d{1,3}|[一二三四五六七八九十]{1,3})(?:\s*[條項點])?"
_BRACKETS = r"[（(](?:[^（）()]|[（(][^（）()]*[）)])*[）)][\s*_]*"
RECAP_RE = re.compile(REVIEW_LINE + r"(?:(?:第\s*[\d一二三四五六七八九十]+\s*|[上前]一?)[輪次版]的?\s*)?(?:漏了?|多了?|不符|missing|extra|mismatch(?:es)?)[\s*_]*"
                      rf"(?:{_POINT}(?:\s*(?:[、,，/~～\-–和與及到至]|and)\s*{_POINT})*[\s*_]*(?:{_BRACKETS})*|(?:{_BRACKETS})+)(?:([:：|])(.*))?", re.I)
DEALT_WITH_RE = re.compile(r"[\s*_]*(?:(?:[-*+]|\d+[.)、])\s+)?[\s*_]*(?:已|(?:resolved|fixed|addressed|done)(?![a-z]))", re.I)  # the start only; the rest is up to the reviewer
NOTHING_RE = re.compile(r"\W*(?:無|沒有|none)\W*", re.I)  # the whole answer, so "無，但第 3 項還沒看" is not nothing
VENDORS = {"Anthropic": r"claude|anthropic|(?<![a-z])(?:opus|sonnet|haiku)(?![a-z])", "OpenAI": r"gpt|openai|codex", "Google": r"gemini|google"}
WRITE_PERMISSIONS = ("admin", "write")  # as GitHub reports them; maintain counts as write
# A new PR has no review yet, and neither has a new push, so these results are expected. The weekly audit does not count them as a catch.
REVIEW_OUTDATED = "GATE-C-NO-BLIND-REVIEW: 審查的是舊版本，請對目前版本重新審查"
WAITING_FOR_REVIEW = "GATE-C-NO-BLIND-REVIEW: 沒有獨立盲審。請由另一家的模型或另一個人用 PR 的「送出審查」寫明獨立盲審者與審查結論"
PR_WORKFLOW, REVIEW_WORKFLOW, HANDOFF_WORKFLOW = (f".github/workflows/{name}.yml" for name in ("pm-gate", "pm-gate-review", "pm-handoff-gate"))
GATE_SETTINGS = ("project.yaml", PR_WORKFLOW, REVIEW_WORKFLOW, HANDOFF_WORKFLOW)  # a PR that changes these changes its own checks
# Agents and tools act on these text files, so they are not just wording: entry files, settings, and everything in a hidden folder.
NOT_WORDING_RE = re.compile(r"(?:.*/)?(?:\..*|(?:agents|claude|gemini)(?:\.[^/]+)?\.md|(?:[^/]*[-_.])?(?:requirements|constraints)(?:[-_.][^/]*)?\.txt|requirements/[^/]+\.txt|cmakelists\.txt)", re.I)
LOCK_SUFFIX = ".p3lock.json"
ERROR_LOG_DEFAULT = "docs/error-log.md"
ERROR_LOG_COLUMNS = (("日期", "日期"), ("類別", "類別"), ("觸發條件", "觸發"), ("根本原因", "原因"), ("補了什麼檢查", "檢查"))  # (name, word in the header)
# A setting or a document does not stop a mistake; a program or a CI workflow can.
CHECK_FILE_EXTS = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".sh", ".rb", ".go", ".java", ".kt", ".php", ".cs", ".rs", ".swift"}
EMPTY_TABLE = "\0empty-table"
HANDOFF_STATES = ("待評估", "等資訊", "AI 可自動執行", "待決策者拍板", "不做")
HANDOFF_STATE_RE = re.compile(r"待評估|等資訊|AI\s*可自動執行|待決策者拍板|待你拍板|不做")  # 待你拍板 is read as 待決策者拍板, but not offered
STAMP_RE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?:(?:T|\s+)(\d{1,2}[:：]\d{2})(?!\d))?(?!\d)")
UNREAD_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}.*?\d{1,2}\s*[:：時點]\s*\d{2}")
STAMP_ONLY_RE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:(?:T|\s+)(\d{1,2}[:：]\d{2})(?::\d{2}(?:\.\d+)?)?)?")
HANDOFF_LINES = (  # (line number, label pattern, human name)
    (2, r"目標", "目標與三個 P"),
    (3, r"已定案", "已定案決定"),
    (4, r"下一步", "下一步"),
)


class Finding(str):
    """A finding that also knows which items of CHECK_ITEMS it is about."""
    items: tuple[str, ...] = ()


def _finding(text: str, *items: str) -> Finding:
    found = Finding(text)
    found.items = items
    return found


# ---------------------------------------------------------------- config

def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Strict, safe subset YAML parser. Raises ValueError on tabs, malformed lines, or duplicate keys."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, Any]] = [(-1, root)]
    lines = text.splitlines()
    for lineno, raw in enumerate(lines, 1):
        stripped = raw.split("#", 1)[0].rstrip()
        if not stripped.strip():
            continue
        leading = raw[: len(raw) - len(raw.lstrip(" \t"))]
        if "\t" in leading:
            raise ValueError(f"Line {lineno}: tabs not allowed in indentation")
        indent = len(leading)
        content = stripped.strip()

        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]

        if content.startswith("- "):
            if not isinstance(parent, list):
                raise ValueError(f"Line {lineno}: list item outside list context")
            parent.append(_parse_scalar(content[2:].strip()))
            continue

        if ":" not in content:
            raise ValueError(f"Line {lineno}: expected 'key: value', got {content!r}")
        key, rest = content.split(":", 1)
        key, rest = key.strip(), rest.strip()
        if not key:
            raise ValueError(f"Line {lineno}: empty key")
        if not isinstance(parent, dict):
            raise ValueError(f"Line {lineno}: mapping key inside list")
        if key in parent:
            raise ValueError(f"Line {lineno}: duplicate key {key!r}")

        if rest == "":
            next_is_list = False
            for nxt in lines[lineno:]:
                ns = nxt.split("#", 1)[0].strip()
                if ns:
                    next_is_list = ns.startswith("- ")
                    break
            child: Any = [] if next_is_list else {}
            parent[key] = child
            stack.append((indent, child))
        elif rest.startswith("[") and rest.endswith("]"):
            inner = rest[1:-1].strip()
            parent[key] = [] if not inner else [_parse_scalar(x.strip()) for x in inner.split(",")]
        else:
            parent[key] = _parse_scalar(rest)
    return root


def _parse_scalar(val: str) -> Any:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
        return val[1:-1]
    if val.lower() in ("true", "false"):
        return val.lower() == "true"
    if val.isdigit():
        return int(val)
    return val


TOP_KEYS = {"project": str, "ssot_dirs": list, "gates": dict}
GATES_KEYS = {
    "forbid_scratch": bool,
    "forbid_local_paths": bool,
    "check_broken_links": bool,
    "check_agents_md_length": bool,
    "agents_max_lines": int,
    "spec_globs": list,
    "delivery_globs": list,
    "pm_report_globs": list,
    "local_path_ignore_globs": list,
    "error_log": str,  # default ERROR_LOG_DEFAULT
    "handoff_since": str,  # YYYY-MM-DD; needs --issue-created. Issues opened before this day keep their old form
    "require_pr_spec": bool,  # default false; needs --pr-body
    "require_pr_review": bool,  # default false; needs --pr-body
}


TYPE_NAMES = {str: "文字", bool: "true 或 false", int: "整數", list: "清單", dict: "含有子欄位的段落"}


def _schema(section: str, data: dict, allowed: dict[str, type]) -> list[str]:
    findings: list[str] = []
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        findings.append(f"CFG-UNKNOWN-KEYS: {section} 有未定義的鍵 {unknown}")
    for key, typ in allowed.items():
        if key in data and type(data[key]) is not typ:
            findings.append(f"CFG-BAD-TYPE: {section}{key} 應為{TYPE_NAMES[typ]}，實際寫的是 {data[key]!r}")
        elif typ is list and not all(isinstance(item, str) for item in data.get(key, [])):
            findings.append(f"CFG-BAD-TYPE: {section}{key} 的每一項都應為文字。只有數字或 true、false 的名稱要加引號")
        elif key in ("spec_globs", "delivery_globs", "pm_report_globs") and not all(map(_usable_glob, data.get(key, []))):
            findings.append(f"CFG-BAD-TYPE: {section}{key} 的每一項都要從專案根目錄起算，不能空白或以 / 開頭，** 要自成一層，例如 docs/specs/**/*.md")
    return findings


def check_config_schema(yaml_text: str) -> list[str]:
    """Strict project.yaml schema: malformed YAML, tabs, unknown or removed keys, and wrong types all fail."""
    try:
        cfg = parse_simple_yaml(yaml_text)
    except ValueError as exc:
        return [f"CFG-MALFORMED: project.yaml 無法解析（{exc}）"]
    findings: list[str] = []
    if cfg.pop("skills", None) is not None:
        findings.append("CFG-REMOVED-SKILLS: project.yaml 的 `skills` 這個設定已移除，請刪除整段")
    findings += _schema("", cfg, TOP_KEYS)
    if isinstance(cfg.get("gates"), dict):
        findings += _schema("gates.", cfg["gates"], GATES_KEYS)
        since = cfg["gates"].get("handoff_since")
        if isinstance(since, str) and not _day(since):
            findings.append(f"CFG-BAD-TYPE: gates.handoff_since 應為 YYYY-MM-DD 的日期，實際是 {since!r}")
    return findings


def _usable_glob(glob: Any) -> bool:
    """False for a pattern that Path.glob refuses."""
    return bool(str(glob)) and not str(glob).startswith("/") and all(part == "**" or "**" not in part for part in str(glob).split("/"))


def _gates(cfg: dict[str, Any]) -> dict[str, Any]:
    gates = cfg.get("gates")
    return gates if isinstance(gates, dict) else {}


def _drop_yaml_comments(text: str) -> str:
    return "\n".join(re.sub(r"""^((?:"[^"]*"|'[^']*'|[^"'#]|(?<=\S)#)*?)(?:^|(?<=\s))#.*$""", r"\1", line) for line in text.splitlines())


def names_private_handbook(text: str) -> bool:
    """True when a workflow names the private handbook anywhere but in a comment or a condition. Every way to fetch it is refused."""
    return any(re.search(r"(?<![\w-])pm-agent-playbook(?![\w-])", line, re.I) and not re.match(r"\s*(?:-\s+)?if\s*:", line) for line in _drop_yaml_comments(text).splitlines())


def workflow_refs(text: str) -> list[str]:
    """Every ref a workflow checks out, with or without quotes."""
    return [m.group(2) for m in re.finditer(r"(?m)^\s*ref:\s*(['\"]?)([A-Za-z0-9_./-]+)\1", text)]


def check_ci_workflow_safety(workflow_text: str) -> list[str]:
    """Caller workflow must check out pm-core by an immutable 40-char commit SHA, and never fetch the private handbook."""
    findings: list[str] = []
    if names_private_handbook(workflow_text):
        findings.append("CI-CROSS-ORG-PRIVATE-REUSABLE: 流程不可以取用私有的 pm-agent-playbook，別的專案沒有權限讀取。請改為簽出公開的 pm-core，並刪掉提到它的行，註解與 if: 條件除外")
        if "pm-core" not in workflow_text:
            return findings
    blocks = re.split(r"(?m)^(?=\s*-\s+)", workflow_text)
    core_blocks = [
        b for b in blocks
        if re.search(r"(?m)^\s*repository:\s*['\"]?champagne5722/pm-core(?:['\"]|\s|#|$)", b)
    ]
    if core_blocks:
        for b in core_blocks:
            refs = workflow_refs(b)
            if not refs:
                findings.append("CI-MISSING-PINNED-REF: 簽出 pm-core 時必須釘選 40 碼提交雜湊")
            for r in refs:
                if not re.fullmatch(r"[0-9a-f]{40}", r):
                    findings.append(f"CI-MUTABLE-REF-FORBIDDEN: ref {r!r} 是可變動的標籤或分支，請改釘 40 碼提交雜湊")
        return findings
    refs = workflow_refs(workflow_text)
    if not refs:
        findings.append("CI-MISSING-PINNED-REF: 簽出 pm-core 時必須釘選 40 碼提交雜湊")
    for r in refs:
        if not re.fullmatch(r"[0-9a-f]{40}", r):
            findings.append(f"CI-MUTABLE-REF-FORBIDDEN: ref {r!r} 是可變動的標籤或分支，請改釘 40 碼提交雜湊")
    return findings


def workflow_problems(text: str) -> list[str]:
    """What is unsafe in one workflow file. A workflow that has nothing to do with pm-core or the handbook is left alone."""
    active = _drop_yaml_comments(text)
    return check_ci_workflow_safety(active) if "pm-core" in active or names_private_handbook(active) else []


# ---------------------------------------------------------------- shared text helpers

def _drop_comments(text: str) -> str:
    """Text as a reader sees it: template hints inside HTML comments are not content. Line numbers stay the same."""
    return re.sub(r"<!--[\s\S]*?-->", lambda m: "\n" * m.group(0).count("\n"), text)


def _drop_quotes(text: str) -> str:
    """Text without the lines quoted from somebody else, also as a list item. "- >= 92%" and "- > 92%" are numbers, not quotes. Line numbers stay the same."""
    return re.sub(r"(?m)^[ \t]*(?:>|(?:(?:[-*+]|\d+[.)])[ \t]+)+>(?!=|[ \t]*\d[^:：\n]*$)).*$", "", text)


def _own_words(text: str) -> str:
    """What the author of a PR description or a review says there, without comments, quotes and code blocks. Every rule about those two texts reads this."""
    return _drop_code(_drop_quotes(_drop_comments(text)))


def _drop_code(text: str) -> str:
    """Text without code blocks: fenced ones, <pre> and <code>, and lines indented by four spaces or a tab after a blank line.

    Inside a list item the four spaces count from its text, and <code> within one line is the same as `code`. Dropped lines stay as blank ones.
    """
    kept, fence, tag, indented, previous, item = [], "", "", False, "", 0  # item: where the text of the current list item starts
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not fence and not tag:
            line = re.sub(r"(`+)[^`]+\1|<code\b[^>]*>([^<`]+)</code>", lambda c: f"`{c.group(2)}`" if c.group(2) else c.group(0), line, flags=re.I)
        if not fence and not tag:  # a tag that is only mentioned in `code` opens nothing, nor does a <code> that is never closed
            m = re.search(r"<(pre|code)\b", re.sub(r"(`+)[^`]+\1", lambda c: " " * len(c.group(0)), line), re.I)
            if m and (m.group(1).lower() == "pre" or re.search("</code>", "\n".join([line[m.end():], *lines[i + 1:]]), re.I)):
                tag = m.group(1)
                kept.append(line[:m.start()])
                line = line[m.end():]
        if tag:
            _, closed, line = re.search(rf"^(.*?)(</{tag}>|$)(.*)$", line, re.I).groups()
            if not closed:
                kept.append("")
                continue
            tag = ""
        m = re.match(r"(\s*(?:(?:[-*+]|\d+[.)])[ \t]+)*)(`{3,}(?!.*`)|~{3,})(.*)$", line)
        if fence:
            if m and not m.group(1).strip() and m.group(2).startswith(fence) and not m.group(3).strip():
                fence = ""
            kept.append("")
            continue
        if m:
            fence = m.group(2)
            item = len(m.group(1).expandtabs(4)) if m.group(1).strip() else item
            kept.append("")
            continue
        wide = line.expandtabs(4)
        indent = len(wide) - len(wide.lstrip())
        if line.strip() and (not previous.strip() or HEADING_RE.match(line)):
            item = min(item, indent)  # text further to the left ends the list item
        indented = indent >= item + 4 and (indented or not previous.strip())
        bullet = None if indented else re.match(r"\s*(?:[-*+]|\d+[.)])\s+(?=\S)", wide)
        item = bullet.end() if bullet else item
        kept.append("" if indented else line)
        previous = line
    return "\n".join(kept)


def field(text: str, label: str, mode: str = "any") -> str | None:
    """Content declared under a label: inline 'label: value' / table cell, or the body of a labelled heading."""
    lines = text.splitlines()
    if mode in ("any", "inline"):
        inline = re.compile(r"^[\s>|*\-+\d.#]*\**[^:：|\n]{0,16}?(?:" + label + r")[^:：|\n]{0,24}?\**\s*[:：|]\s*(.*)$", re.I)
        for i, line in enumerate(lines):
            m = inline.match(line)
            if not m:
                continue
            rest = m.group(1).strip().strip("*|").strip()
            if rest:
                return rest
            if _empty_row(line):
                continue
            body = []
            for nxt in lines[i + 1:]:
                if not nxt.strip() or HEADING_RE.match(nxt.strip()):
                    break
                body.append(nxt)
            if body:
                return "\n".join(body).strip()
    if mode in ("any", "heading"):
        lab = re.compile(label, re.I)
        for i, line in enumerate(lines):
            h = HEADING_RE.match(line.strip())
            if not (h and lab.search(h.group(2))):
                continue
            body = []
            for nxt in lines[i + 1:]:
                h2 = HEADING_RE.match(nxt.strip())
                if h2 and len(h2.group(1)) <= len(h.group(1)):
                    break
                body.append(nxt)
            return "\n".join(body).strip()
    return None


def _blank(content: str | None, open_question: bool = False) -> bool:
    """The one test for a field that is not filled in: nothing, a placeholder, or text that starts by saying it comes later."""
    return content is None or bool(PLACEHOLDER_RE.match(content) or (OPEN_STUB_RE if open_question else STUB_RE).match(content))


def _empty_row(line: str) -> bool:
    """For a line whose label has no value: True when it is a table row, so the lines below belong to other fields."""
    return line.lstrip().startswith("|") and line.count("|") >= 3


def _bare(line: str) -> str:
    return re.sub(r"^[\s>*+\-]*", "", line)


def _own_field(parent: str, line: str) -> bool:
    """True when the line is a 'name：value' field that belongs to the parent label above it, such as a pre-mortem role."""
    name = re.match(r"[^:：|]{1,20}(?=[:：])", _bare(line))
    return bool(name and PARENT_RE.fullmatch(_bare(parent)) and (ROLE_RE.search(name.group(0)) or not OTHER_FIELD_RE.search(name.group(0))))


def _labelled(text: str, label: str) -> dict[int, str]:
    """Every line that belongs to a label, by line index: the labelled line's own value, its nested lines, or its section."""
    rx = re.compile(r"^[\s>|*\-+\d.#]*[^:：|\n]{0,16}?(?:" + label + r")([^:：|\n]*)(?:[:：|](.*))?$", re.I)
    lines = text.splitlines()
    picked: dict[int, str] = {}
    for i, line in enumerate(lines):
        m = rx.match(line)
        if not m:
            continue
        heading = HEADING_RE.match(line.strip())
        value = (m.group(1) if m.group(2) is None else m.group(2)).strip("*| \t")
        picked.setdefault(i, "" if heading else value)
        open_ended = not (m.group(2) or "").strip("*| \t") and not _empty_row(line)  # its list follows below
        indent, bulleted = len(line) - len(line.lstrip()), bool(re.match(r"\s*[-*+]\s", line))
        started = False
        for j, nxt in enumerate(lines[i + 1:], i + 1):
            h = HEADING_RE.match(nxt.strip())
            if h and not (heading and len(h.group(1)) > len(heading.group(1))):
                break
            if not heading:
                if not nxt.strip():
                    if open_ended and not started:
                        continue
                    break
                nested = len(nxt) - len(nxt.lstrip()) > indent
                if not nested and not (open_ended and (not bulleted or _own_field(line, nxt))):
                    break
            started = True
            picked.setdefault(j, nxt)
    return picked


def _filled(lines: Any) -> bool:
    """True when at least one line says something, not just a placeholder, a label without a value, or a stray word."""
    return any(not _blank(l) and not _blank(re.sub(r"^[^:：]{1,20}[:：]", "", l)) and len(re.sub(r"\W", "", l)) >= 4 for l in lines)


def _names_metric(name: str, label: str = L_SUCCESS) -> bool:
    """True when a field or heading name carries the label itself, not "結果落在中間時（未達成功指標）"."""
    outside = re.sub(r"[（(][^）)]*[）)]?", "", name)
    name = outside if re.search(L_SUCCESS, outside, re.I) else name
    return bool(re.search(label, name, re.I)) and not CASE_NAME_RE.search(name)


def _has_fields(lines: list[str]) -> bool:
    return any(FIELD_LINE_RE.search(QUOTED_RE.sub("", line)) for line in lines)


def _metric_body(name: str, body: list[str], title: str = "") -> str | None:
    """The text of a heading after its colon and the text below a success label, or None when it is a section split into fields, which needs a field of its own for the metric."""
    end = next((i for i, line in enumerate(body) if OTHER_P1_RE.match(line)), None)
    whole_section, split = _names_metric(name, L_DEFINITION), _has_fields(body[:end])
    if (split and (whole_section or end is not None)) or (whole_section and end is not None):
        return None
    if split and not title and any(m and _names_metric(m.group(1), L_DEFINITION) for m in map(SUCCESS_LINE_RE.match, body)):
        return None  # the section has a field "成功的定義" of its own, so that field decides
    return title if title and split else "\n".join([title, *body[:end]]).strip()


def _success_metric(text: str) -> str | None:
    """What the spec gives as its success metric: a field named after the metric itself, else one named "成功的定義"."""
    found = _metric_named(text, L_METRIC)
    return _metric_named(text, L_DEFINITION) if found is None else found


def _metric_named(text: str, label: str) -> str | None:
    """The success metric under this label. In a section that is split into fields only the field with that name counts, never the numbers of its neighbours."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = SUCCESS_LINE_RE.match(line)
        if not m or not _names_metric(m.group(1), label) or HEADING_RE.match(line.strip()) or (i + 1 < len(lines) and _is_rule(lines[i + 1])):
            continue  # a heading is judged below by what it holds, and a table header is not a field
        value = m.group(2).strip("*| \t")
        if value:
            return value
        if _empty_row(line):
            continue
        indent, bulleted, body = len(line) - len(line.lstrip()), re.match(r"\s*[-*+]\s", line), []
        for nxt in lines[i + 1:]:
            if not nxt.strip() and not body:
                continue
            next_field = (len(nxt) - len(nxt.lstrip()) <= indent and not nxt.lstrip().startswith("|") and _has_fields([nxt])
                          and (bulleted or not re.match(r"\s*[-*+]\s", nxt)))
            if not nxt.strip() or HEADING_RE.match(nxt.strip()) or next_field:
                break
            body.append(nxt)
        found = _metric_body(m.group(1), body) if body else None
        if found is not None:
            return found
    for i, line in enumerate(lines):
        h = HEADING_RE.match(line.strip())
        titled = SUCCESS_LINE_RE.match(line) if h else None
        name, title = titled.groups() if titled else (h.group(2) if h else "", "")
        if not _names_metric(name, label):
            continue
        body = []
        for nxt in lines[i + 1:]:
            h2 = HEADING_RE.match(nxt.strip())
            if h2 and len(h2.group(1)) <= len(h.group(1)):
                break
            body.append(nxt)
        found = _metric_body(name, body, title.strip("*| \t"))
        if found is not None:
            return found
    return None


def _is_rule(line: str) -> bool:
    return bool(re.fullmatch(r"[\s|:\-]+", line)) and "-" in line and "|" in line


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table_rows(lines: list[str]) -> list[tuple[list[str], list[str]]]:
    """(header, cells) for every table row that is not a header or a rule."""
    header, out = [], []
    for line, following in zip(lines, lines[1:] + [""]):
        if not line.lstrip().startswith("|"):
            header = []
        elif _is_rule(following):
            header = _cells(line)
        elif not _is_rule(line):
            out.append((header, _cells(line)))
    return out


def _entries(lines: Any) -> list[list[str]]:
    """Each line or table row as 'label：value' parts. Table cells take their label from the header, and from the first column when that names the row."""
    lines, out, header = list(lines), [], []
    for i, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            header = []
            out.append([part for part in re.split("[；;。]", line) if part.strip()])
        elif i + 1 < len(lines) and _is_rule(lines[i + 1]):
            header = _cells(line)
        elif not _is_rule(line):
            cells = _cells(line)
            named = zip(header, cells) if header and FIRST_COLUMN_RE.search(header[0]) else zip(header[1:], cells[1:])
            pairs = [(cells[0], " ".join(cells[1:])), *named]
            out.append([f"{name}：{value}" for name, value in pairs if not _blank(value)])
    return [e for e in out if e]


def _states(parts: list[str], i: int, label: str) -> bool:
    """True when part i carries the label with a value, on the same line or, for a bare label, in the next part."""
    m = (re.match(r"^(?:[^:：]{0,30}[:：])?[^:：]{0,16}?(?:" + label + r")[^:：]{0,16}[:：](.*)$", parts[i], re.I)
         or re.match(r"^(?:[^:：]{0,30}[:：])?[\W\d_]*(?:" + label + r")([^:：]*)$", parts[i], re.I))
    if not m:
        return False
    return not _blank(m.group(1)) or (not m.group(1).strip("* \t") and i + 1 < len(parts) and not _blank(parts[i + 1]))


def _inside(path: Path, repo: Path) -> bool:
    """True when the path, after following symlinks and '..', is still inside the repo."""
    try:
        path.resolve().relative_to(repo.resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _link_names(target: str) -> list[str]:
    return [name for name in dict.fromkeys((target, urllib.parse.unquote(target), urllib.parse.unquote(target.partition("?")[0]))) if name]


def _resolve_link(base: Path, repo: Path, target: str, inside_only: bool = False) -> Path | None:
    """The file or folder a link leads to, as written or without its percent-encoding and its ?query."""
    for name in _link_names(target):
        found = _existing(base, repo, name, inside_only)
        if found:
            return found
    return None


def _existing(base: Path, repo: Path, target: str, inside_only: bool) -> Path | None:
    for cand in ((base / target), (repo / target.lstrip("/"))):
        if inside_only and not _inside(cand, repo):
            continue
        try:
            if cand.exists():
                return cand.resolve()
        except (OSError, ValueError):  # e.g. a link target longer than the file system allows
            continue
    return None


def _named_files(text: str, base: Path, repo: Path) -> list[Path]:
    """Existing files inside the repo whose path is written in the text, plain or as a link."""
    tokens = re.split(r"[\s`、，；,;()（）\[\]<>「」]+", text)
    found = (_resolve_link(base, repo, re.split(r"[:：#]", token)[0].rstrip("。."), inside_only=True) for token in tokens)
    return [f for f in found if f and f.is_file()]


# ---------------------------------------------------------------- Gate 1

def _basis_targets(text: str) -> list[str]:
    return [t for t in MD_LINK_RE.findall(text) if not URL_SCHEME_RE.match(t)]


def _basis(text: str, base: Path, repo: Path, inside_only: bool = False, own: Path | None = None) -> list[tuple[str, Path | None]]:
    """Local link targets in the spec, with the file each leads to (None when it does not exist). A folder and the spec itself are no basis."""
    links = [(t, _resolve_link(base, repo, t, inside_only)) for t in _basis_targets(text)]
    return [(t, found) for t, found in links if not found or (found.is_file() and found != (own and own.resolve()))]


def _basis_hash(basis: list[tuple[str, Path | None]]) -> str:
    return hashlib.sha256(b"".join(found.read_bytes() for _, found in basis if found)).hexdigest()[:16]


def _check_lock(name: str, lock_path: Path, p3_hash: str) -> list[str]:
    if not lock_path.is_file():
        return [_finding(f"GATE-A-TRIANGLE-INVALIDATED: {name} 引用了依據文件，但沒有鎖定檔 {lock_path.name}。確認 P1 與 P2 後，"
                         "用 --gate 1 --spec <規格檔> --refresh-lock 產生鎖定檔，並和規格一起提交", "沒有鎖定檔")]
    try:
        prev = json.loads(lock_path.read_text(encoding="utf-8")).get("p3_hash")
    except (ValueError, AttributeError):
        prev = "unreadable"
    if prev == p3_hash:
        return []
    return [_finding(f"GATE-A-TRIANGLE-INVALIDATED: {name} 的依據文件已變動或被刪除（{prev} -> {p3_hash}），P1 與 P2 必須重新確認後，再用 --refresh-lock 更新鎖定檔 {lock_path.name}", "依據已變動")]


def stale_specs(specs: list[Path], repo: Path, changed: set[str]) -> list[str]:
    """Specs that cite a changed or deleted file, or whose lock was changed or deleted. Only the lock is compared, so an old spec is not held to newer fields."""
    findings: list[str] = []
    for p in specs:
        lock = _lock_of(p)
        basis = _basis(_drop_comments(_read(p)), p.parent, repo, own=p)
        cited = {found.relative_to(repo.resolve()).as_posix() for _, found in basis if found and _inside(found, repo)}
        # A deleted basis leads nowhere any more, so both places it may have been are compared with the changed files.
        cited |= {os.path.relpath(place, repo).replace(os.sep, "/") for target, found in basis if not found
                  for name in _link_names(target) for place in (p.parent / name, repo / name.lstrip("/"))} & changed
        if cited & changed or (cited and lock.relative_to(repo).as_posix() in changed):
            findings += _check_lock(p.relative_to(repo).as_posix(), lock, _basis_hash(basis))
    return findings


def _lock_of(spec: Path) -> Path:
    return spec.with_name(spec.name + LOCK_SUFFIX)


def _unverified_basis(text: str, name: str) -> list[str]:
    """P3 lines, anywhere in the spec, that still say they are unverified: P3 sections, the impact table, and lines that cite a document or a source. Link titles and quoted terms are names, not statements. The lists of unknowns are where open questions belong."""
    lines = text.splitlines()
    open_questions = _labelled(text, "|".join((L_UNKNOWNS, L_TOP_THREE, L_PREMORTEM)))
    basis = set(_labelled(text, "|".join((L_P3, L_IMPACT, r"參考資料|資料來源|references?\b"))))
    decisions = _labelled(text, "|".join((L_SUCCESS, L_GUARDRAIL, L_SCOPE, L_STOP, L_VERIFY, L_GOAL, L_PIVOT, L_PROTOTYPE, L_WALKTHROUGH)))
    basis |= {i for i, l in enumerate(lines) if i not in decisions and (_basis_targets(l) or re.search(r"(?:來源|出處|\bsource)\s*[:：]", l, re.I))}
    return [f"GATE-A-P3-UNVERIFIED: {name} 第 {i + 1} 行的依據還沒查證，查證並附出處後才能開工：{lines[i].strip()[:80]}"
            for i in sorted(basis) if i not in open_questions and UNVERIFIED_RE.search(re.sub(r"\[[^\]]*\](?=\()|「[^」]*」", "", lines[i]))]


def _impact_problem(text: str) -> str:
    """What is missing from the system impact table; empty when every module says its state and its conflict with today."""
    lines = list(_labelled(text, L_IMPACT).values())
    rows = [(h, c) for h, c in _table_rows(lines) if re.search("影響|衝突|impact|conflict", " ".join(h), re.I)]  # another table may follow
    if not rows:
        reason = NO_SYSTEM_RE.search(text)
        return "" if reason and _filled([reason.group(1)]) else "沒有系統現況衝擊表（表頭寫模組、影響、與現況衝突）。不碰系統的變更改寫「不碰系統：原因」"
    answered = lambda v: not _blank(v) or bool(re.fullmatch(r"\W*(?:無|沒有|none)\W*", v, re.I))  # "無" is an answer here
    shared = any(map(answered, _labelled("\n".join(l for l in lines if not l.lstrip().startswith("|")), r"(?:衝突|conflict)(?=[*_\s]*(?:[:：|]|$))").values()))
    bad = []
    for header, cells in rows:
        conflicts = [i for i, h in enumerate(header) if re.search("衝突|conflict", h, re.I)]
        told = any(answered(cells[i]) for i in conflicts if i < len(cells)) or (shared and not any(cells[i] for i in conflicts if i < len(cells)))
        if _blank(cells[0]) or not told or not any(IMPACT_STATE_RE.match(c) and not IMPACT_CHOICES_RE.search(c) for i, c in enumerate(cells) if i and i not in conflicts):
            bad.append("未寫模組名稱的一列" if _blank(cells[0]) else cells[0])
    return f"系統現況衝擊表沒有填完整：{'、'.join(bad)}。每列寫模組、影響（沿用、要改、不影響擇一）與現況衝突，沒有衝突寫「無」" if bad else ""


def _new_flow_missing(text: str, base: Path, repo: Path) -> list[tuple[str, str]]:
    """(item, what is missing). A new flow is approved on something to click and at least one real case that was walked through."""
    missing = []
    place = "\n".join(_labelled(text, L_PROTOTYPE).values())
    if not re.search(r"https?://\w", place) and not any(f.suffix.lower() in PROTOTYPE_EXTS for f in _named_files(place, base, repo)):
        missing.append(("可點擊雛形", "可點擊雛形的位置（網址，或專案內存在的畫面檔，例如 .html）"))
    lines = list(_labelled(text, L_WALKTHROUGH).values())
    column = lambda header, cells, label: any(re.search(label, h, re.I) and not _blank(c) for h, c in zip(header, cells))
    walked = any(column(h, c, r"案例|\bcase\b") and column(h, c, r"結果|\bresult\b") for h, c in _table_rows(lines))
    parts = [part for entry in _entries(l for l in lines if not l.lstrip().startswith("|")) for part in entry]
    if not walked and not all(any(_states(parts, i, label) for i in range(len(parts))) for label in (r"案例|\bcase\b", r"結果|\bresult\b")):
        missing.append(("實際案例推演", "實際案例推演（至少一筆走過的案例與結果）"))
    return missing


def _practice(entry: list[str]) -> str:
    """What an outside practice is, without where it comes from. Empty for a line that only gives another source."""
    text = "；".join(re.sub(r"^[\s>*\-+#]*(?:\d+[.)、]\s)?", "", part) for part in entry)
    for source in re.findall(rf"(?:^|；)\s*{_SOURCE_LABEL}([^；]+)", text, re.I):  # in a table the source is also part of the row
        text = text.replace(source.strip(), "")
    text = re.sub(rf"{_SOURCE_LABEL}[^；]*|(?:(?:參考|網址|連結|\blink|\burl)[^:：；\n]{{0,8}}[:：]\s*)?https?://[^\s)）；、，]+", "", text, flags=re.I)
    return re.sub(r"[\W_]", "", text)


def _sourced_practices(entries: list[list[str]]) -> int:
    """How many different practices have a source. A line without a practice, or indented under one, belongs to the practice above it."""
    seen, current, owner, described = set(), "", None, False  # owner: indentation of the practice that the lines below it belong to
    link_only = re.compile(r"[^:：]{1,20}[:：]\s*<?https?://\S+|\[[^\]]*\]\([^)]*\)")
    for entry in entries:
        first = entry[0]
        indent, bare = len(first) - len(first.lstrip()), re.sub(r"^[\s>*\-+\d.)、]*", "", "；".join(entry)).strip()
        practice, sourced = _practice(entry), any(SOURCE_RE.search(part) for part in entry)
        if owner is not None and indent <= owner:
            owner = None
        if practice and owner is None and not (indent and described and link_only.fullmatch(bare)):  # "官方文件：網址" next to "做法：…" is one more source
            current = practice
            described = sourced or bool(re.search(r"[:：]\s*\w", first))  # a line that only names a group owns nothing
            owner = indent if described else None
        told = re.search(r"[，,]\s*(?!https?:)\w", bare)  # "來源：甲公司官網，免填地址" says what is done there; a source alone does not
        if sourced and (current or told):
            seen.add(current or bare)
    return len(seen)


def _escalation_sections(text: str, name: str, tier: str, base: Path, repo: Path) -> list[str]:
    """Pre-mortem, top three unknowns, outside comparison and pivot alternative. Only what is written counts."""
    missing: list[tuple[str, str]] = []  # (item, what is missing)
    parts = [part for entry in _entries(_labelled(text, L_PREMORTEM).values()) for part in entry]
    roles = [human for human, label in PREMORTEM_ROLES if not any(_states(parts, i, label) for i in range(len(parts)))]
    if roles:
        missing.append(("事前驗屍", f"事前驗屍的{'、'.join(roles)}"))

    parts = [part for entry in _entries(_labelled(text, L_TOP_THREE).values()) for part in entry]
    counts, previous = dict.fromkeys((human for human, _ in TOP_THREE_PARTS), 0), set()
    for i, part in enumerate(parts):
        said = {human for human, label in TOP_THREE_PARTS if _states(parts, i, label)}
        if "選項" in said and re.search(r"建議\s*[^\s:：]|recommend", part, re.I):
            said.add("建議")  # "選項：A 或 B，建議 A" on one line
        if said:
            for human in said - previous:  # "選項 A：" directly followed by "選項 B：" is still one unknown
                counts[human] += 1
            previous = said
    missing += [("前三大未知", f"前三大未知的{human}（只有 {n} 項，至少 3 項）") for human, n in counts.items() if n < 3]
    if tier == "usability-new-flow":
        missing += _new_flow_missing(text, base, repo)
    listed = lambda: "、".join(what for _, what in missing)
    findings = [_finding(f"GATE-A-P3-PREMORTEM-INCOMPLETE: {name} 的風險分級是 {tier}，缺少：{listed()}", *(item for item, _ in missing))] if missing else []

    missing = []
    pivot = _labelled(text, L_PIVOT)
    entries = _entries(line for i, line in _labelled(text, L_EXTERNAL).items() if i not in pivot)
    sourced = _sourced_practices(entries)
    if sourced < 2:
        missing.append(("外部對標", f"外部對標（附來源的外部做法只有 {sourced} 個，至少 2 個，每個寫在自己的一行並附來源）"))
    if not _filled(l for l in pivot.values() if not NO_PIVOT_RE.match(l)):
        missing.append(("換賽道替代方案",) * 2)
    if missing:
        findings.append(_finding(f"GATE-A-P3-EXTERNAL-INCOMPLETE: {name} 的風險分級是 {tier}，缺少：{listed()}", *(item for item, _ in missing)))
    return findings


def _approved(text: str) -> bool:
    """True when the decision-maker approval names a person and a date, and does not say it was refused or is pending.

    A sentence that only mentions an approval, or quotes how to write one, is not an approval.
    """
    unquoted = QUOTED_RE.sub(lambda m: "" if DATE_RE.search(m.group(0)) else m.group(0), text)
    approval = field("\n".join(line for line in unquoted.splitlines() if not APPROVAL_LINE_RE.search(line) or OWN_APPROVAL_RE.match(line)), L_APPROVAL)
    return bool(approval and DATE_RE.search(approval) and len(APPROVAL_WORDS_RE.sub("", approval)) >= 2
                and not NOT_APPROVED_RE.search(approval) and not REFUSED_RE.search(approval))


def check_settings_change(changed: set[str], pr_body: str) -> list[str]:
    """The PR is checked with its own version of these files, so changing them always needs an approval in the PR text."""
    touched = [path for path in GATE_SETTINGS if path in changed]
    if not touched or _approved(_drop_empty_fields(pr_body)):
        return []
    return [_finding(f"GATE-A-P2-NO-DECISION-APPROVAL: 本次變更改到把關設定（{'、'.join(touched)}），PR 說明必須寫「決策者核准：核准人，日期」，例如「決策者核准：王小明，2026-12-20」。{APPROVAL_HINT}", "改把關設定的核准")]


def analyze_spec(spec_path: Path, repo: Path, lock_path: Path | None = None, refresh_lock: bool = False, ssot_dirs: list[str] | None = None) -> dict[str, Any]:
    """Gate 1 on one spec file. Returns findings plus the declared risk tier and whether a decision-maker was involved."""
    if not spec_path.is_file():
        return {"spec": spec_path.name, "findings": [f"GATE-A-MISSING-SPEC: 找不到規格檔 {spec_path}"],
                "risk_tier": None, "escalated": False, "p3_hash": None}
    return analyze_spec_text(spec_path.read_text(encoding="utf-8", errors="ignore"), spec_path.name, spec_path.parent, repo, lock_path, refresh_lock,
                             ssot_dirs=ssot_dirs, own=spec_path)


def analyze_spec_text(text: str, name: str, base: Path, repo: Path, lock_path: Path | None = None,
                      refresh_lock: bool = False, inside_only: bool = False, ssot_dirs: list[str] | None = None, own: Path | None = None) -> dict[str, Any]:
    """Gate 1 rules on spec text. inside_only refuses basis links that leave the repo (used for untrusted PR text).

    own is the spec's own file. ssot_dirs are the folders that hold the project's knowledge; without them any file in the repo will do.
    """
    res: dict[str, Any] = {"spec": name, "findings": [], "risk_tier": None, "escalated": False, "p3_hash": None}
    findings: list[str] = res["findings"]
    text = _drop_comments(text)
    findings += _unverified_basis(text, name)  # before trimming, so the line numbers match the file
    original = text.strip()
    text = _drop_empty_fields(original)  # an empty label must not borrow the next field as its value

    # P1 成功的定義
    success = _success_metric(text)
    if _blank(success) or not METRIC_RE.search(OTHER_P1_RE.sub("", success or "")):
        findings.append(_finding(f"GATE-A-NO-METRIC: {name} 的成功定義沒有可量測的主要指標（需要數字與單位或門檻）。段落裡分了欄位時，要有「成功指標：」這一欄，其他欄位的數字不算", "成功指標"))
    if _blank(field(text, L_GUARDRAIL)):
        findings.append(f"GATE-A-P1-NO-GUARDRAIL: {name} 沒有寫反指標（護欄指標）")
    verify = field(text, L_VERIFY) or ""
    if _blank(verify) or not WHEN_RE.search(verify) or UNDECIDED_RE.search(verify) or len(re.sub(r"\W", "", verify)) < 8:
        findings.append(_finding(f"GATE-A-NO-METRIC: {name} 沒有寫明驗收時點：之後什麼時候、用什麼驗證它對不對，例如「上線滿 28 天後，看結帳完成率」", "驗收時點"))
    scope, stop = field(text, L_SCOPE), field(text, L_STOP)
    missing = [human for human, value in (("不做範圍", scope), ("止損線", stop)) if _blank(value)]
    if not missing and scope == stop:
        missing = ["止損線"]  # one line under a shared label
    if missing:
        findings.append(_finding(f"GATE-A-P1-NO-BOUNDARY: {name} 沒有寫{'與'.join(missing)}。不做範圍（這次不處理什麼）與止損線（碰到什麼就停手）要分開寫", *missing))

    # P2 正確的方向 + 五級產品風險分流
    goal = field(text, L_GOAL)
    if _blank(goal) or len(goal or "") < 8:
        findings.append(f"GATE-A-P2-NO-RESTATED-GOAL: {name} 沒有重述目標")
    tier_text = field(text, L_TIER)
    tiers = sorted(set(re.findall(r"(?<![a-z-])(" + "|".join(sorted(RISK_TIERS, key=len, reverse=True)) + r")(?![a-z-])", (tier_text or "").lower())))
    if len(tiers) != 1:
        why = "沒有宣告" if tier_text is None else ("宣告了多個" if tiers else "宣告的值不在清單內")
        findings.append(f"GATE-A-P2-NO-RISK-TIER: {name} 的風險分級{why}，必須是下列其中一個：{', '.join(RISK_TIERS)}")
        tier = None
    else:
        tier = tiers[0]
    res["risk_tier"] = tier
    approved = res["escalated"] = _approved(text if inside_only else _own_words(text))  # PR text comes without quotes and code blocks already
    override = field(text, L_OVERRIDE)
    core_override = bool(override and YES_RE.match(override))
    if not approved and (tier in ESCALATION_TIERS or core_override):
        reason = f"風險分級 {tier}" if tier in ESCALATION_TIERS else "變更核心範圍或資料結構"
        findings.append(_finding(f"GATE-A-P2-NO-DECISION-APPROVAL: {name} 屬於{reason}，開工前必須有決策者核准，例如「王小明，2026-12-20」。{APPROVAL_HINT}", "規格的核准"))

    # P3 內部背景知識：依據連結存在 + 三角失效雜湊
    basis = _basis(original, base, repo, inside_only, own)
    linked = [found for _, found in basis if found]
    if not any(_inside(found, repo / folder) for found in linked for folder in ssot_dirs or ["."]) and len(linked) == len(basis):
        where = f"知識正本（project.yaml 的 ssot_dirs：{'、'.join(map(str, ssot_dirs))}）裡" if ssot_dirs else "專案內"
        findings.append(_finding(f"GATE-A-P3-NO-INTERNAL-BASIS: {name} 沒有連到任何{where}的依據文件。連到資料夾或規格自己不算", "依據連結"))
    findings += [_finding(f"GATE-A-P3-NO-INTERNAL-BASIS: {name} 引用的依據文件不存在：{target}", "依據文件存在") for target, found in basis if not found]
    impact = _impact_problem(text)
    if impact:
        findings.append(_finding(f"GATE-A-P3-NO-INTERNAL-BASIS: {name} {impact}", "系統現況衝擊表"))
    p3_hash = res["p3_hash"] = _basis_hash(basis)

    if lock_path and not refresh_lock:
        findings += _check_lock(name, lock_path, p3_hash) if linked or lock_path.is_file() else []
    elif lock_path:
        lock_path.write_text(json.dumps({"p3_hash": p3_hash}, indent=2) + "\n", encoding="utf-8")

    # P3 還不知道的事：每份規格都要列，後三類風險另外要事前驗屍、前三大未知與外部對標
    unknowns = [l for l in _labelled(text, L_UNKNOWNS).values() if not _blank(l, open_question=True)]
    if not any(len(re.sub(r"\W", "", NO_UNKNOWNS_RE.sub("", l))) >= (3 if NO_UNKNOWNS_RE.match(l) else 1) for l in unknowns):
        findings.append(f"GATE-A-P3-NO-UNKNOWNS: {name} 沒有列出未知風險。至少寫一項，真的沒有時寫「無」並附原因")
    if tier in ESCALATION_TIERS:
        findings += _escalation_sections(text, name, tier, base, repo)
    return res


def specs_mentioned(pr_body: str, specs: list[Path], repo: Path) -> list[Path]:
    """Known spec files whose repo path appears in the PR body: plain path, markdown link, or blob URL.

    Only files already matched by spec_globs are candidates, so a path written in the body is never opened by itself.
    """
    texts = (pr_body, urllib.parse.unquote(pr_body))
    found = []
    for p in specs:
        rel = re.escape(p.relative_to(repo).as_posix())
        rx = re.compile(r"(?:^|[^A-Za-z0-9_./-]|(?:^|[^A-Za-z0-9_./-])\.?/|https?://\S+/(?:blob|tree)/\S+/)" + rel
                        + r"(?![A-Za-z0-9_/-]|\.[A-Za-z0-9])", re.M)
        if _inside(p, repo) and any(rx.search(t) for t in texts):
            found.append(p)
    return found


def check_gate_a(spec_path: Path, repo: Path, lock_path: Path | None = None, refresh_lock: bool = False) -> list[str]:
    return analyze_spec(spec_path, repo, lock_path, refresh_lock)["findings"]


# ---------------------------------------------------------------- Gate 2

def _walk(repo: Path):
    """Yield project files. Worktrees that a tool keeps inside the project are separate checkouts, so they are pruned."""
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in IGNORED_PATH_PARTS
                   and not TOOL_WORKTREES_RE.fullmatch(Path(root, d).relative_to(repo).as_posix())]
        for fn in files:
            yield Path(root) / fn


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _has_real_local_path(line: str, is_md: bool) -> bool:
    """Judge each path on its own, so a synthetic example never hides a real path on the same line."""
    line = re.sub(r"https?://\S+", "", line)
    for m in REAL_LOCAL_PATH_RE.finditer(line):
        tok = m.group(0)
        if WEB_ROUTE_RE.match(line, m.start()) and not LOCAL_USE_RE.search(line[:m.start()]):
            continue
        if SYNTHETIC_LOCAL_PATH_RE.match(tok) or (is_md and not MD_HOME_PATH_RE.fullmatch(tok)):
            continue
        return True
    return False


def check_gate_b(repo: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    """Gate 2: tracked .scratch/, real local user paths, broken markdown links, AGENTS.md line limit."""
    gates = _gates(cfg)
    findings: list[str] = []

    scratch_files: list[str] = []
    if gates.get("forbid_scratch", True):
        proc = subprocess.run(["git", "-C", str(repo), "ls-files", ".scratch"], capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            scratch_files = [l for l in proc.stdout.splitlines() if l.strip()]
    if scratch_files:
        findings.append(f"GATE-B-SCRATCH-TRACKED: 有 {len(scratch_files)} 個 .scratch/ 暫存檔被納入版本控制")

    local_path_hits: list[str] = []
    broken_links: list[str] = []
    unresolved_mentions: list[str] = []
    check_paths = gates.get("forbid_local_paths", True)
    check_links = gates.get("check_broken_links", True)
    ignore_globs = gates.get("local_path_ignore_globs", [])
    # Bad types are reported by check_config_schema; ignore them here instead of crashing or matching everything.
    ignore_globs = [g for g in ignore_globs if isinstance(g, str)] if isinstance(ignore_globs, list) else []
    for p in _walk(repo):
        suffix = p.suffix.lower()
        if suffix not in ACTIVE_EXTS:
            continue
        rel = p.relative_to(repo).as_posix()
        content = _read(p)
        skip_paths = p.name.endswith(MINIFIED_SUFFIXES) or any(fnmatch.fnmatch(rel, g) for g in ignore_globs)
        if check_paths and not skip_paths:
            for idx, line in enumerate(content.splitlines(), 1):
                if _has_real_local_path(line, suffix == ".md"):
                    local_path_hits.append(f"{rel}:{idx}")
                    break
        if check_links and suffix == ".md" and not TOOL_SKILLS_RE.match(rel):
            no_fences = re.sub(r"```[\s\S]*?```", "", content)
            for target in MD_LINK_RE.findall(re.sub(r"`[^`\n]*`", "", no_fences)):
                if URL_SCHEME_RE.match(target) or any(ch in target for ch in "<>{}*$") or target.lower() in ("url", "path"):
                    continue
                if not _resolve_link(p.parent, repo, target):
                    broken_links.append(f"{rel} -> {target}")
            for target in re.findall(r"`([A-Za-z0-9._-]+/[A-Za-z0-9._/-]+\.md)`", no_fences):
                if not _resolve_link(p.parent, repo, target):
                    unresolved_mentions.append(f"{rel} -> {target}")
    if local_path_hits:
        findings.append(f"GATE-B-LOCAL-PATH: 有 {len(local_path_hits)} 個檔案寫死真實的本機使用者路徑，例如 {local_path_hits[0]}")
    if broken_links:
        findings.append(f"GATE-B-BROKEN-LINK: 有 {len(broken_links)} 個文件內部連結失效，例如 {broken_links[0]}")

    agents_md_lines = 0
    agents_md_findings: list[str] = []
    max_lines = gates.get("agents_max_lines")
    max_lines = max_lines if type(max_lines) is int else 150  # a wrong type is reported by check_config_schema
    agents_md = repo / "AGENTS.md"
    if gates.get("check_agents_md_length", True) and agents_md.is_file():
        agents_md_lines = len(_read(agents_md).splitlines())
        if agents_md_lines > max_lines:
            agents_md_findings.append(f"GATE-B-AGENTS-MD-TOO-LONG: AGENTS.md 有 {agents_md_lines} 行（上限 {max_lines}）")
    findings += agents_md_findings

    return {
        "findings": findings,
        "scratch_count": len(scratch_files),
        "scratch_sample": scratch_files[:5],
        "local_path_count": len(local_path_hits),
        "local_path_hits": local_path_hits[:10],
        "broken_link_count": len(broken_links),
        "broken_link_sample": broken_links[:10],
        "unresolved_mention_count": len(unresolved_mentions),
        "unresolved_mention_sample": unresolved_mentions[:10],
        "agents_md_lines": agents_md_lines,
        "agents_md_max_lines": max_lines,
        "agents_md_findings": agents_md_findings,
    }


# ---------------------------------------------------------------- Gate 3

def _visible_text(path: Path, raw: str) -> str:
    """Reader-visible text. HTML is flattened to markdown-like lines so the same label rules apply."""
    if path.suffix.lower() not in (".html", ".htm"):
        return raw
    t = re.sub(r"<(script|style|svg)\b[\s\S]*?</\1>", "", raw, flags=re.I)
    # One table row is one line, whatever its cells contain, and it starts with a pipe so that an empty first cell stays a cell.
    t = re.sub(r"<tr\b[\s\S]*?</tr>", lambda m: re.sub(r"\s+|</?(?:p|div|li|ul|ol|br)\b[^>]*>", " ", m.group(0), flags=re.I), t, flags=re.I)
    t = re.sub(r"\s*(?:</?(?:thead|tbody|tfoot)\b[^>]*>\s*)*<tr\b[^>]*>", "\n| ", t, flags=re.I)
    t = re.sub(r"</tr>", "", t, flags=re.I)
    t = re.sub(r"</?table\b[^>]*>", "\n\n", t, flags=re.I)
    t = re.sub(r"<h([1-6])\b[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", t, flags=re.I)
    t = re.sub(r"</t[dh]>", " | ", t, flags=re.I)
    t = re.sub(r"</(?:p|div|li|h[1-6]|section|ul|ol)>|<br\s*/?>", "\n", t, flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", " ", t))


def _norm(identity: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", identity).lower())


def _no_evidence(cell: str) -> bool:
    """True for a cell that is blank or only a placeholder, also with a remark in brackets behind it."""
    cell = html.unescape(re.sub(r"</?[a-z]+\s*/?>", "", cell, flags=re.I))
    bare = re.sub(r"[（(][^）)]*[）)]", "", cell)
    return bool(NO_EVIDENCE_RE.fullmatch(cell) or EVIDENCE_STUB_RE.match(cell) or (re.search(r"\w", bare) and NO_EVIDENCE_RE.fullmatch(bare)))


def _claimed_proof(line: str) -> str | None:
    """What a line outside a table gives as evidence for its own claim, as in "某項完成，證據：紀錄 3". None when it is not such a line."""
    m = None if "|" in line else re.search(r"(?:" + L_PROOF + r")[*_\s]*[:：][*_\s]*(.*)$", line, re.I)
    claim = re.split(r"[\s，,；;。:：]", line[:m.start()])[:-1] if m else []
    return m.group(1) if m and any(re.search(r"[^\W\d_]", part) for part in claim) else None


def _tables(text: str) -> list[list[list[str]]]:
    """Every run of table lines as rows of cells, header first. Works without outer pipes and without a |---| rule."""
    tables: list[list[list[str]]] = [[]]
    for line in text.splitlines():
        if "|" not in line:
            tables.append([])
        elif not _is_rule(line):
            tables[-1].append([c.strip() for c in re.split(r"(?<!\\)\|", re.sub(r"^\||(?<!\\)\|$", "", line.strip()))])
    return [rows for rows in tables if rows]


def _proof_columns(header: list[str]) -> list[int]:
    """The columns that hold evidence. One that is named just "證據" wins over "證據說明"; "證據類型" never holds any."""
    named = [i for i, h in enumerate(header) if re.search(L_PROOF, h, re.I) and not re.search(L_CLAIM, h, re.I)]
    return [i for i in named if re.fullmatch(r"[\W_]*(?:" + L_PROOF + r")[\W_]*", header[i], re.I)] or [i for i in named if not KIND_RE.search(header[i])]


def _table_evidence(rows: list[list[str]]) -> tuple[int, list[str]]:
    """(rows with evidence, claims without) of one table."""
    header, *body = rows
    if re.search(L_PROOF, header[0], re.I) and any(re.fullmatch(r"缺口\w*|gaps?", cells[0], re.I) for cells in body):  # one field per row
        return (0, [header[0]]) if _no_evidence(" ".join(header[1:])) else (1, [])
    claims = [i for i, h in enumerate(header) if re.search(L_CLAIM, h, re.I)]
    others = [i for i, h in enumerate(header) if i not in claims and not KIND_RE.search(h)]
    proof = _proof_columns(header) or [i for i in others if re.search(L_EVIDENCE, header[i], re.I)]
    if not proof and not claims:  # a table under an evidence heading whose columns have other names
        proof = [i for i in others if i and not GAP_RE.search(header[i])]
    good, unbacked = 0, []
    for n, cells in enumerate(body, 1):
        if all(map(_no_evidence, cells)) and not any(re.search(r"\w", cells[i]) for i in claims if i < len(cells)):
            continue  # an unfilled row
        if all(i >= len(cells) or _no_evidence(cells[i]) for i in proof):
            unbacked.append(next((cells[i] for i in claims or [0] if i < len(cells) and i not in proof and cells[i]), f"第 {n} 列"))
        else:
            good += 1
    return good, unbacked


def _without_gaps(text: str) -> str:
    """Text without the gap statement, as a section or as a list item with nested lines. An honest gap is not a claim without evidence."""
    kept, level, indent = [], 0, -1
    for line in text.splitlines():
        heading, item = HEADING_RE.match(line.strip()), re.match(r"(\s*)(?:[-*+]\s+)?[*_]*(?:缺口|gaps?\b)", line, re.I)
        if heading and not 0 < level < len(heading.group(1)):
            level = len(heading.group(1)) if GAP_RE.search(heading.group(2)) and not re.search(L_EVIDENCE, heading.group(2), re.I) else 0
        nested = indent >= 0 and (not line.strip() or len(line) - len(line.lstrip()) > indent)
        if not nested:
            indent = len(item.group(1)) if item else -1
        if not level and indent < 0:
            kept.append(line)
    return "\n".join(kept)


def _gap_stated(visible: str) -> bool:
    """True when the gaps are written down, or said to be none. A gap field, column or section that only holds a placeholder is not a statement."""
    lines, said, mentioned = visible.splitlines(), [], False  # said: what each place meant for the gaps says; one that was left empty does not count
    for i, line in enumerate(lines):
        heading, item = HEADING_RE.match(line.strip()), GAP_ITEM_RE.match(line)
        if heading:
            body = field("\n".join(lines[i:]), re.escape(heading.group(2)), mode="heading") if GAP_RE.search(heading.group(2)) and not re.search(L_EVIDENCE, heading.group(2), re.I) else ""
        elif item:
            body = item.group(1) if re.search(r"\w", item.group(1)) else re.split(r"\n\s*(?:\n|#)", "\n".join(lines[i + 1:]).strip("\n"))[0]
        else:
            body, mentioned = "", mentioned or ("|" not in line and bool(GAP_RE.search(line)))
        said.append(next((l for l in (body or "").splitlines() if re.search(r"\w", l) and not _blank(l, open_question=True)), body or ""))
    for header, *rows in _tables(visible):
        for cells in ([] if any(re.search(f"{L_PROOF}|{L_CLAIM}", h, re.I) for h in header[1:]) else [header]) + rows:
            if re.fullmatch(r"[\W_]*(?:缺口\w*|gaps?)[\W_]*", cells[0], re.I):  # one field per row
                said.append(" ".join(cells[1:]))
            elif cells is not header:
                said += [c for c, h in zip(cells, header) if re.search(r"缺口|\bgaps?\b", h, re.I)]
                mentioned = mentioned or any(map(GAP_RE.search, cells))
    said = [text for text in said if re.search(r"\w", text)]
    return all(NOTHING_RE.fullmatch(text) or not _blank(text, open_question=True) for text in said) if said else mentioned


def _evidence(visible: str) -> tuple[int, list[str]]:
    """(claims with evidence, claims without). Only tables prove something: the ones in the evidence section, and every other one with an evidence column."""
    claimed = _without_gaps(visible)
    section = field(claimed, L_EVIDENCE, mode="heading")
    tables = _tables(section) if section is not None else [rows for rows in _tables(claimed) if re.search(L_EVIDENCE, " ".join(rows[0]), re.I)][:1]
    tables += [rows for rows in _tables(claimed) if _proof_columns(rows[0]) and rows not in tables]
    tables += [rows for rows in _tables(visible) if _proof_columns(rows[0]) and re.search(L_CLAIM, " ".join(rows[0]), re.I) and rows not in tables]
    good, unbacked = 0, []
    for rows in tables:
        found, missing = _table_evidence(rows)
        good, unbacked = good + found, unbacked + missing
    lines = [line for line in (section or "").splitlines() if line.strip()] + [""]
    for line, following in zip(lines, lines[1:]):  # a list proves nothing, but a claim in it that admits to have no evidence is not let through
        said = _claimed_proof(line)
        continues = following.lstrip().startswith("|") or len(following) - len(following.lstrip()) > len(line) - len(line.lstrip())
        if said is not None and _no_evidence(said) and (re.search(r"\w", said) or not continues):
            unbacked.append(re.sub(r"^[\s>*+\-]+", "", line).strip())
    return good, unbacked


def analyze_delivery(path: Path, is_pm_report: bool, is_delivery: bool) -> tuple[list[str], dict[str, int | None]]:
    """Gate 3 on one file: findings, plus the closing numbers for the event log. The review belongs to the PR, not to a file."""
    raw = _drop_comments(_read(path))
    visible = _drop_empty_fields(_visible_text(path, raw))
    findings = _proof_findings(path.name, visible)
    if is_pm_report:
        if path.suffix.lower() in (".html", ".htm") and "<svg" not in raw:
            findings.append(f"GATE-C-NO-DIAGRAM: {path.name} 沒有內嵌 SVG 圖")
        if not _filled(_labelled(visible, L_SENIOR_NOTE).values()):
            findings.append(f"GATE-C-NO-SENIOR-NOTE: {path.name} 沒有寫「資深產品經理會多看的一點」")
    closing, record = _closing(path.name, visible)
    return findings + (closing if is_delivery else []), record


def check_gate_c(report_path: Path, is_pm_report: bool, is_delivery: bool = False) -> list[str]:
    """Gate 3. Files that are neither a declared delivery artifact nor a PM report are never flagged."""
    if not (is_pm_report or is_delivery):
        return []
    return analyze_delivery(report_path, is_pm_report, is_delivery)[0]


def _closing(name: str, visible: str) -> tuple[list[str], dict[str, int | None]]:
    """The closing numbers and the business chain. A missing number is None in the record, never zero."""
    record: dict[str, int | None] = {}
    missing, items = [], []
    written = lambda label, value: re.search(r"^[\s>|*_\-+\d.#]*[^:：|\n]{0,8}?(?:" + label + r")[*_ \t]*(?:[（(][^）)\n]*[）)][*_ \t]*)?(?:[:：|]|\n)[\s*_]*"
                                             + value, visible, re.I | re.M)
    for key, human, label in CLOSING_NUMBERS:
        m = written(label, r"(\d+)(?!\d|[ \t]*(?:[%％]|\.\d|(?:[~～\-–—]|[至到])[ \t]*\d))")
        record[key] = int(m.group(1)) if m else None
        if not m:
            missing.append(human)
            items.append("結案數字")
    m = written(L_TRACED, r"(\d+)[ \t]*[/／][ \t]*(\d+)(?!\d|[ \t]*[/／.]\d)")
    traced, total = map(int, m.groups()) if m else (0, 0)
    record.update(zip(TRACED_KEYS, (traced, total) if 0 < total >= traced else (None, None)))
    if record[TRACED_KEYS[1]] is None:
        missing.append("設計條目對回目標句的比例")
        items.append(missing[-1])
    if not _filled(_labelled(visible, L_CHAIN).values()):
        missing.append("商業回推鏈")
        items.append(missing[-1])
    return ([_finding(f"GATE-C-CLOSING-INCOMPLETE: {name} 缺少或未填：{'、'.join(missing)}（次數寫 0 或正整數，沒有發生就寫 0；比例寫成 12/12）", *items)] if missing else []), record


def _proof_findings(name: str, visible: str) -> list[str]:
    """Evidence and gap rules shared by delivery files, PM reports and the PR description."""
    findings: list[str] = []
    backed, unbacked = _evidence(visible)
    if unbacked:
        findings.append(f"GATE-C-NO-EVIDENCE: {name} 有 {len(unbacked)} 條完成聲明沒有證據：{'、'.join(unbacked[:5])}。對帳表要有「證據」欄；證據空白，或只寫「待補」「未驗證」「無」都不算。還沒完成或還沒驗證的項目，移到缺口說明")
    elif not backed:
        claim = "宣稱完成或全部通過，但" if CLAIM_RE.search(visible) else ""
        shown = f"。{SHOWN_HINT}" if name == PR_NAME else ""  # in a file they do count
        findings.append(f"GATE-C-NO-EVIDENCE: {name} {claim}沒有寫了證據的對帳表（表頭寫「完成聲明」與「證據」，每項聲明一列。清單不算證據）{shown}")
    if not _gap_stated(visible):
        findings.append(f"GATE-C-NO-GAP-STATEMENT: {name} 沒有說明缺口，或只寫了「待補」這類佔位字（沒有缺口也要明寫「缺口：無」）")
    return findings


def _declared(text: str, label: str) -> list[str]:
    """Every value written after a label that starts its line, one per line. Prose such as 'Reviewer notes: ...' does not match."""
    rx = re.compile(r"^[\s>|*_\-+\d.#]*(?:" + label + r")\s*(?:[（(][^）)]*[）)]|模型|識別|model)?[\s*_]*[:：|](.*)$", re.I)
    return [m.group(1).strip("*_`| \t。") for m in map(rx.match, text.splitlines()) if m]


def _verdicts(text: str) -> list[str]:
    """Every verdict in the review: what follows "審查結論" and a colon, or the line below it when that is empty or the words are a heading.

    A sentence that only mentions the words, or quotes how to write them, is not a verdict. Neither is a line about an earlier round.
    """
    skip = r"(?:[\s*_]|</?\w+>)*"
    label = r"(?:" + L_VERDICT + r")" + skip + r"(?:[（(][^）)]*[）)]" + skip + r")?"
    said, title = re.compile(label + r"[:：|](.*)$", re.I), re.compile(r"(?:#{1,6}\s.*?|[\W\d_]*)" + label + r"[\W_]*", re.I)
    unquoted = (QUOTED_RE.sub(lambda m: "" if re.search(L_VERDICT, m.group(0), re.I) else m.group(0), line)
                for line in text.splitlines())
    earlier = re.compile(rf"[\W\d_]*(?:上一?|前一?)[輪次版]的?(?:{L_VERDICT})(?!.*(?:{L_VERDICT}))", re.I)
    lines = [line for line in unquoted if re.search(r"\w", line) and not earlier.match(line) and (re.search(L_VERDICT, line, re.I) or not (_pr_identities(line, L_REVIEWER) or _declared(line, "|".join(rx for _, rx in REVIEW_LISTS))))]
    values = []
    for line, following in zip(lines, lines[1:] + [""]):
        m = said.search(line)
        value = m.group(1).strip("*_`|:： \t。") if m else ""
        if value:
            values.append(value)
        elif (m or title.fullmatch(line.strip())) and not said.search(following):
            values.append(following.strip("*_`|:：-+ \t。"))
    return values


def _list_head(name: str) -> re.Pattern:
    return re.compile(REVIEW_LINE + r"(?:" + name + r")[\s*_]*(?:[:：|](.*))?", re.I)


ANY_LIST_RE = _list_head("|".join(rx for _, rx in REVIEW_LISTS))


def _said_under(lines: list[str], i: int, value: str) -> list[str]:
    """What line i of a review says: the value on the line itself and the lines that belong to it."""
    line = lines[i]
    said, indent = [value] if value else [], len(line) - len(line.lstrip())
    bullet = re.compile(r"\s*(?:[-*+]|\d+[.)、])\s").match
    listed = not bullet(line)  # a list right below a plain line belongs to it
    for nxt in lines[i + 1:]:
        if not nxt.strip() and not said:
            continue
        nested = len(nxt) - len(nxt.lstrip()) > indent
        if not nxt.strip() or HEADING_RE.match(nxt) or ANY_LIST_RE.fullmatch(nxt) or RECAP_RE.fullmatch(nxt) or _declared(nxt, f"{L_VERDICT}|[^:：|]{{0,8}}(?:{L_REVIEWER})") or (value and not nested and not (listed and bullet(nxt))):
            break
        if re.search(r"\w", nxt):
            said.append(nxt.strip())
    return said


def _review_list(text: str, label: str) -> list[str]:
    """What the review writes under one of its three lists, for every place it does. A label with a number or brackets is not a list of this round."""
    lines, own = text.splitlines(), _list_head(label)
    found = ["\n".join(_said_under(lines, i, (m.group(1) or "").strip("*_`| \t"))) for i, m in enumerate(map(own.fullmatch, lines)) if m]
    return [value for value in found if value]


def _open_recaps(text: str) -> list[str]:
    """The lines about a point of an earlier round whose result does not start with "已" or a word like "fixed". In a table the result is the last cell."""
    lines, still = text.splitlines(), []
    for i, line in enumerate(lines):
        m = RECAP_RE.fullmatch(line)
        if not m or not (m.group(1) or HEADING_RE.match(line)):  # without a colon it is a sentence, unless it is a heading
            continue
        value = m.group(2) or ""
        if m.group(1) == "|" or line.lstrip().startswith("|"):
            said = [cell for cell in re.split(r"(?<!\\)\|", value) if cell.strip("*_ \t")][-1:]
        else:
            said = _said_under(lines, i, value.strip("*_ \t"))[:1]
        if not said or not DEALT_WITH_RE.match(said[0]):
            still.append(line.strip()[:40])
    return still


def _pr_identities(text: str, label: str) -> list[str]:
    """Every builder or reviewer declared in PR text. A blank, a placeholder or a verdict is not an identity."""
    label = r"[^:：|\n]{0,20}?(?:" + label + ")"  # words before the label are fine, as in '本次建置者'
    names = (re.sub(r"[（(][^）)]*[）)]", "", value).strip("*_`| \t") for value in _declared(text, label))
    return [n for n in names if _norm(n) and not PLACEHOLDER_RE.match(n) and not NOT_APPROVED_RE.search(n) and not VERDICT_RE.match(_norm(n))]


def vendors_of(name: str) -> set[str]:
    """The AI vendors a written name belongs to. Empty for a person or a name nobody listed; it is never guessed."""
    name = unicodedata.normalize("NFKC", name)  # full-width letters are the same letters
    return {vendor for vendor, rx in VENDORS.items() if re.search(rx, name, re.I)}


def _named_vendors(text: str, label: str) -> set[str]:
    """The vendors declared under a label. Words in brackets are remarks, unless the vendor is named only there, as in '審查子代理（Claude Sonnet 5）'."""
    values = _declared(text, r"[^:：|\n]{0,20}?(?:" + label + ")")
    return {v for value in values for v in vendors_of(re.sub(r"[（(][^）)]*[）)]", "", value)) or vendors_of(value)}


def _drop_empty_fields(text: str) -> str:
    """Remove unfilled template parts (empty headings, labels and tables), so a blank template proves nothing."""
    kept: list[str] = []  # built bottom-up, so kept[-1] is the line that follows
    for line in reversed(text.splitlines()):
        bare = line.strip()
        following = next((k.strip() for k in reversed(kept) if k.strip()), "")
        heading, next_heading = HEADING_RE.match(bare), HEADING_RE.match(following)
        if heading or re.fullmatch(r"#{1,6}", bare):
            if not following or (next_heading and heading and len(next_heading.group(1)) <= len(heading.group(1))):
                continue
        elif re.search(r"[:：][*_]*$", bare) and _claimed_proof(bare) is None:  # a claim with blank evidence is not an unfilled label
            marker = re.match(r"[\s>*+\-]*", line).group(0)
            after = kept[-1] if kept else ""
            sibling = re.match(r"[\s>*+\-]*", after).group(0) == marker and re.match(r"[^:：|]{1,20}[:：]", after[len(marker):])
            if not following or next_heading or (sibling and not _own_field(line, after)):
                continue
        elif "|" in bare:
            after = kept[-1].strip() if kept else ""
            is_separator = bool(re.fullmatch(r"[\s|:\-]+", bare)) and "-" in bare
            if not is_separator and not re.sub(r"[\s|]", "", bare):
                continue  # row with only blank cells
            if is_separator and "|" not in after:
                kept.append(EMPTY_TABLE)
                continue
            if after == EMPTY_TABLE:
                kept.pop()
                continue
        kept.append(line)
    return "\n".join(l for l in reversed(kept) if l != EMPTY_TABLE)


def _pr_key() -> str:
    """On GitHub the ref names the PR, so reruns of one PR are counted once and two PRs are counted twice."""
    return os.environ.get("GITHUB_REF") or PR_NAME


def small_fix(pr_body: str, changed: set[str] | None, gates: dict[str, Any]) -> dict[str, Any] | None:
    """None when the PR text does not say it is a small fix. Otherwise whether it counts as one, and why not.

    Nobody can tell from the text whether a change is really small, so the files it touches decide. Deleted files count too.
    """
    text = _drop_empty_fields(pr_body)
    sizes = [re.sub(r"[（(][^）)]*[）)]", "", v).strip("*_`| \t。") for v in _declared(text, L_SIZE)]
    if not sizes or not all(map(SMALL_RE.fullmatch, sizes)):
        return None
    globs = [g for key in ("spec_globs", "delivery_globs", "pm_report_globs") if isinstance(gates.get(key), list) for g in gates[key]]
    touched = sorted(p for p in changed or () if p in GATE_SETTINGS or p.endswith(LOCK_SUFFIX) or any(_glob_covers(str(g), p) for g in globs))
    card = [human for human, label in CARD_FIELDS if not _filled(_labelled(text, label).values())]
    reason = ("沒有本次變更檔案的清單，無法確認改了什麼" if not changed else f"改到規格、交付、報告或把關設定（{'、'.join(touched)}）" if touched
              else f"短驗收卡沒有寫清楚：{'、'.join(card)}" if card else "")
    return {"applies": not reason, "reason": reason}


def small_fix_review(changed: set[str], repo: Path, fork_point: str) -> str:
    """Why a small fix still needs an independent review. Empty when it only edits .md and .txt files that were there before and still are."""
    other = sorted(p for p in changed if Path(p).suffix.lower() not in (".md", ".txt") or NOT_WORDING_RE.fullmatch(p))
    if other:
        return f"改到說明文字以外的檔案、設定或入口檔（{'、'.join(other)}）"
    if not fork_point:
        return "沒有提供 --base，無法確認是否新增或刪除檔案"
    # M is an edit in place. Added, deleted and renamed files, and a file that became a link, are not.
    proc = subprocess.run(["git", "-C", str(repo), "diff", "--no-renames", "--relative", "--name-only", "-z", "--diff-filter=M", fork_point], capture_output=True, check=False)
    moved = sorted(changed - set(proc.stdout.decode("utf-8", "ignore").split("\0")))
    return f"新增或刪除了檔案（{'、'.join(moved)}）" if moved else ""


def check_pr_review(pr_body: str, pr_reviews: str) -> tuple[list[str], dict[str, str]]:
    """The one definition of an independent review, plus who built and who reviewed.

    It is the latest formal PR review by an account that can write to the repo. It must be about the current commit,
    list what is missing, extra and mismatched, say that it passed with nothing on those three lists,
    and name another reviewer than the builder, who is named in the PR description. Two models of one vendor are not independent.
    pr_reviews is JSON: {"head_sha", "reviews": [{"body", "state", "commit_id", "submitted_at", "permission"}]}.
    """
    data = json.loads(pr_reviews or "{}")
    # A reply to a line comment is a review without text and decides nothing. A withdrawn review stays the latest one, so an older pass does not come back.
    submitted = [r for r in data.get("reviews", []) if r["state"] in ("CHANGES_REQUESTED", "DISMISSED") or (r["body"].strip() and r["state"] != "PENDING")]
    counted = sorted((r for r in submitted if r["permission"] in WRITE_PERMISSIONS), key=lambda r: r["submitted_at"])
    latest = counted[-1] if counted else None
    text = _own_words(latest["body"]) if latest else ""  # a quoted verdict or an example is not this verdict
    builders, reviewers = _pr_identities(pr_body, L_BUILDER), _pr_identities(text, L_REVIEWER)
    passed = any(map(PASS_RE.fullmatch, _declared(text, L_VERDICT))) and all(map(PASS_RE.fullmatch, _verdicts(text)))

    problems = [] if builders else [("建置者", f"PR 說明沒有寫明建置者（{NAME_HINT}）。{SHOWN_HINT}")]
    if latest is None:
        problems.append(("目前版本的審查", WAITING_FOR_REVIEW.partition(": ")[2] + ("。已送出的審查來自沒有寫入權限的帳號，不算" if submitted else "")))
    elif latest["state"] == "DISMISSED":
        problems.append(("目前版本的審查", "最新一則審查已撤銷，更早的審查不會恢復效力。請對目前版本重新送出審查"))
    elif latest["commit_id"] != data["head_sha"]:
        problems.append(("目前版本的審查", REVIEW_OUTDATED.partition(": ")[2]))
    else:
        if latest["state"] == "CHANGES_REQUESTED" or not passed:
            problems.append(("審查結論", "最新一則審查的結論不是通過。通過時，審查內文要有獨立的一行「審查結論：通過」，其他寫成「審查結論：」的行與「審查結論」標題的下一行也只能寫通過"))
        lists = {name: _review_list(text, label) for name, label in REVIEW_LISTS}
        absent = [name for name, said in lists.items() if not said]
        unsolved = [name for name, said in lists.items() if not all(map(NOTHING_RE.fullmatch, said))]
        if absent:
            problems.append(("漏了、多了、不符", f"最新一則審查沒有逐條列出：{'、'.join(absent)}。「漏了：」「多了：」「不符：」三項各自獨立一行，後面直接接冒號，不加編號或括號，沒有問題就寫「無」"))
        if passed and unsolved:
            problems.append(("漏了、多了、不符", f"最新一則審查還列著問題（{'、'.join(unsolved)}），不算通過。逐條處理後重新審查，三項都只寫「無」才算通過，補充說明另起一段。回顧上一輪的項目時，標籤後帶編號或括號，例如「漏了（原本的問題）：已補齊」"))
        if passed and (still := _open_recaps(text)):
            problems.append(("漏了、多了、不符", f"最新一則審查回顧上一輪時，有項目沒有先寫處理結果（{'；'.join(still[:3])}），不算通過。還沒處理的問題，寫進「漏了：」「多了：」「不符：」三項，並改成「審查結論：不通過」。"
                                            "已處理的，冒號後先寫「已…」，例如「已補齊」「已說明不改的原因」；表格寫在最後一格"))
        if not reviewers:
            problems.append(("獨立盲審者", f"最新一則審查沒有寫明獨立盲審者（{NAME_HINT}）"))
    findings = [_finding(f"GATE-C-NO-BLIND-REVIEW: {problem}", item) for item, problem in problems]
    if set(map(_norm, reviewers)) & set(map(_norm, builders)):
        findings.append(_finding(f"GATE-C-SELF-REVIEW: 盲審者與建置者相同，自己審自己不算獨立盲審。兩者其實不同時，{NAME_HINT}", "同一個名稱"))
    elif shared := _named_vendors(text, L_REVIEWER) & _named_vendors(pr_body, L_BUILDER):
        findings.append(_finding(f"GATE-C-SELF-REVIEW: 盲審者與建置者是同一家（{'、'.join(sorted(shared))}）的模型。同一家的模型互審不算獨立盲審，請改由另一家的模型或另一個人審查", "同一家廠商"))
    return findings, {"builder": (builders or [""])[0], "reviewer": (reviewers or [""])[0]}


# ---------------------------------------------------------------- Gate 4

def _check_files(cell: str, base: Path, repo: Path) -> set[str]:
    """Repo paths of the existing programs and CI workflows that the cell names."""
    return {f.relative_to(repo.resolve()).as_posix() for f in _named_files(cell, base, repo)
            if f.suffix.lower() in CHECK_FILE_EXTS or f.parent == (repo / ".github/workflows").resolve()}


def _error_rows(text: str) -> list[tuple[int, dict[str, str]]]:
    """(line number, cell by column name) for every filled row of the error log."""
    # Examples and template hints are not rows. Keep their line breaks, so the line numbers match the file.
    lines = re.sub(r"<!--[\s\S]*?-->|```[\s\S]*?```", lambda m: "\n" * m.group(0).count("\n"), text).splitlines() + [""]
    split = lambda line: [c.replace("**", "").strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
    is_row, is_rule = (lambda line: line.lstrip().startswith("|")), re.compile(r"\s*\|[\s|:\-]*-[\s|:\-]*").fullmatch
    known = lambda cells: {name for name, word in ERROR_LOG_COLUMNS if any(word in c for c in cells)}
    is_log = lambda cells: len(known(cells)) >= (2 if "日期" in known(cells) else 3)  # a guide to the categories has fewer of these columns
    titles = [split(line) for i, line in enumerate(lines[:-1]) if is_row(line) and is_rule(lines[i + 1])]
    if any(len(known(cells)) == len(ERROR_LOG_COLUMNS) for cells in titles):
        is_log = lambda cells: len(known(cells)) == len(ERROR_LOG_COLUMNS)  # the log is complete, so any other table is something else
    elif not any(map(is_log, titles)):
        is_log = known  # columns are missing: hold the closest table to the rule instead of passing the file
    header: list[str] = []  # kept across blank lines and text, so a gap in the table never hides a row
    other = False  # inside a table that is not the log
    rows = []
    for lineno, line in enumerate(lines[:-1], 1):
        if not is_row(line):
            other = False
            continue
        cells = split(line)
        if is_rule(lines[lineno]) and (is_log(cells) or lineno == 1 or not is_row(lines[lineno - 2])):  # a title is above a |---| rule, and starts its table
            other = not is_log(cells)
            header = header if other else cells
            continue
        if not other and any(c.strip(":- ") for c in cells):  # not the rule under the header, nor an unfilled row
            rows.append((lineno, {name: next((c for h, c in zip(header, cells) if word in h), "") for name, word in ERROR_LOG_COLUMNS}))
    return rows


def _match_old_rows(rows: list[dict[str, str]], old: list[dict[str, str]]) -> tuple[list[dict[str, str] | None], list[dict[str, str]]]:
    """(for each row the row it was before this change, or None when it is new; the old rows that are gone).

    A row is the same one when nothing changed, else when date and trigger did not, else when category and check did not.
    """
    was: list[dict[str, str] | None] = [None] * len(rows)
    left = list(old)
    for same in (("日期", "觸發條件", "類別", "補了什麼檢查"), ("日期", "觸發條件"), ("類別", "補了什麼檢查")):
        for i, row in enumerate(rows):
            if was[i] is None:
                was[i] = next((o for o in left if all(o[k] == row[k] for k in same)), None)
                if was[i] is not None:
                    left.remove(was[i])
    return was, left


def _error_log_path(cfg_gates: dict[str, Any]) -> str:
    location = cfg_gates.get("error_log")
    return location if isinstance(location, str) and location else ERROR_LOG_DEFAULT


def merge_base(repo: Path, base: str) -> str:
    """The commit this change started from. Empty when git cannot tell."""
    proc = subprocess.run(["git", "-C", str(repo), "merge-base", "--end-of-options", base, "HEAD"], capture_output=True, text=True, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def error_log_before(repo: Path, commit: str) -> str:
    """The error log as it was in that commit, wherever its settings placed it."""
    def show(rel: str) -> str:
        proc = subprocess.run(["git", "-C", str(repo), "show", f"{commit}:./{rel}"], capture_output=True, check=False)
        return proc.stdout.decode("utf-8", "ignore") if proc.returncode == 0 else ""
    try:
        return show(_error_log_path(_gates(parse_simple_yaml(show("project.yaml")))))
    except ValueError:
        return show(ERROR_LOG_DEFAULT)


def check_error_log(path: Path, repo: Path, changed: set[str] | None = None, before: str = "") -> tuple[list[str], int]:
    """Gate 4: findings and the number of rows. A missing file or an empty table passes.

    changed: the files of this change. The rows it adds to before are then held to a check from the same change.
    """
    if not _inside(path, repo):
        return [_finding("GATE-D-ERROR-LOG: 錯誤紀錄檔必須放在專案內，請修正 project.yaml 的 gates.error_log", *CHECK_ITEMS["GATE-D-ERROR-LOG"])], 0
    text = _read(path) if path.is_file() else ""
    rows, findings = _error_rows(text), []
    for lineno, row in rows:
        blank = [name for name, value in row.items() if _blank(value)]
        if blank:
            findings.append(_finding(f"GATE-D-ERROR-LOG: {path.name} 第 {lineno} 行沒有填：{'、'.join(blank)}（第一次發生時，「補了什麼檢查」寫「只記錄」）", "欄位沒填"))
    if changed is None or path.relative_to(repo).as_posix() not in changed:
        before = text  # nothing was added, or nobody said what changed
    cells = [row for _, row in rows]
    was, gone = _match_old_rows(cells, [row for _, row in _error_rows(before)])
    for key in dict.fromkeys(_norm(row["類別"]) for row in cells if not _blank(row["類別"])):
        mine = [(row, old) for row, old in zip(cells, was) if _norm(row["類別"]) == key]
        category, checks = mine[0][0]["類別"], [row["補了什麼檢查"] for row, _ in mine]
        files = [_check_files(c, path.parent, repo) for c in checks]
        unchecked = sum(not f for f in files)
        if unchecked > 1:
            findings.append(_finding(f"GATE-D-ERROR-LOG: {path.name} 的類別「{category}」已經是第 {len(checks)} 次發生，其中 {unchecked} 列沒有指到檢查。"
                            "只有第一次可以只記錄，其餘每一列的「補了什麼檢查」都要寫出專案內實際存在的測試或檢查程式路徑（程式檔或 .github/workflows/ 的流程檔）", "重複發生要有新檢查"))
            continue
        known = sum(old is not None for _, old in mine) + sum(_norm(row["類別"]) == key for row in gone)
        repeats = len(checks) - max(known, 1)  # rows this change adds, without the first time ever
        fresh = sum(bool(named & (changed or set())) for (row, old), named in zip(mine, files) if old is None or old["補了什麼檢查"] != row["補了什麼檢查"])
        if fresh < repeats:
            findings.append(_finding(f"GATE-D-ERROR-LOG: {path.name} 的類別「{category}」已經是第 {len(checks)} 次發生，但沒有附上新的檢查。"
                            "「補了什麼檢查」要指到這次變更新增或修改的測試或檢查程式，只指到原本就有、這次沒動的檔案不算", "重複發生要有新檢查"))
    return findings, len(rows)


# ---------------------------------------------------------------- handoff whiteboard

class Stamp(NamedTuple):
    """A date, plus HH:MM when it was written. Times are wall-clock times in the whiteboard's timezone."""
    date: dt.date
    time: dt.time | None = None

    def __str__(self) -> str:
        return self.date.isoformat() + (f" {self.time:%H:%M}" if self.time is not None else "")

    def newer_than(self, other: "Stamp") -> bool:
        """Compare to the minute when both sides have a time, otherwise by date only."""
        if self.time is not None and other.time is not None:
            return (self.date, self.time) > (other.date, other.time)
        return self.date > other.date


def parse_stamp(text: str, whole: bool = False) -> Stamp | None:
    """First 'YYYY-MM-DD[ HH:MM]' or ISO 8601 time in the text. whole: the text must hold nothing else."""
    m = STAMP_ONLY_RE.fullmatch((text or "").strip()) if whole else STAMP_RE.search(text or "")
    if not m:
        return None
    try:
        clock = dt.time(*map(int, re.split("[:：]", m.group(2)))) if m.group(2) else None
        return Stamp(dt.date.fromisoformat(m.group(1)), clock)
    except ValueError:
        return None


def _day(text: Any) -> dt.date | None:
    """The date when the text is exactly YYYY-MM-DD."""
    stamp = parse_stamp(text, whole=True) if isinstance(text, str) else None
    return stamp.date if stamp and len(text.strip()) == 10 else None


def opened_before_start(created: str, since: Any) -> bool:
    """True for an issue opened before gates.handoff_since. When either date is missing or unreadable, the issue is checked."""
    opened, start = _day(created), _day(since)
    return bool(opened and start and opened < start)


def check_handoff(path: Path, latest_comment_date: str = "") -> list[str]:
    """Four-line handoff whiteboard at the top of a ticket or handoff note. Reads text only, never labels.

    Line 1 狀態: one of five plain states + date and time. Line 2 目標與三個 P. Line 3 已定案決定. Line 4 下一步.
    A newer comment makes the whiteboard stale. Without a time on line 1, a comment on the same day cannot be compared, so it fails too.
    """
    if not path.is_file():
        return [_finding(f"HANDOFF-INCOMPLETE: 找不到交接白板 {path}", *CHECK_ITEMS["HANDOFF-INCOMPLETE"])]
    # Headings, HTML comments and blank lines do not count.
    board = [re.sub(r"^[\s>*\-+]*(?:\d+[.)、]\s*)?", "", l).replace("**", "").strip()
             for l in _drop_comments(_read(path)).splitlines() if l.strip() and not l.lstrip().startswith("#")][:4]
    board += [""] * (4 - len(board))
    findings: list[str] = []
    states = {re.sub(r"\s+", "", s) for s in HANDOFF_STATE_RE.findall(board[0])}
    stamp = parse_stamp(board[0])
    unread_time = stamp is not None and stamp.time is None and bool(UNREAD_TIME_RE.search(board[0]))
    if not board[0].startswith("狀態") or len(states) != 1 or stamp is None or unread_time:
        findings.append(_finding(
            f"HANDOFF-INCOMPLETE: {path.name} 第 1 行必須是「狀態：<狀態> YYYY-MM-DD HH:MM」（日期與時間之間只用一個空白），狀態只能是下列其中一個：{'、'.join(HANDOFF_STATES)}", "狀態與時間"
        ))
    missing = []
    for lineno, label, human in HANDOFF_LINES:
        line = board[lineno - 1]
        content = re.split(r"[:：]", line, maxsplit=1)[1].strip() if re.search(r"[:：]", line) else ""
        nothing = re.sub(r"[（(][^）)]*[）)]", "", content).strip("。. ") == "無"
        ok = bool(re.match(label, line)) and (not _blank(content) or nothing)
        if lineno == 2:
            _, *named = re.split(r"(?<![A-Za-z0-9])P([123])(?!\d)", content)
            ok = ok and {p for p, said in zip(named[::2], named[1::2]) if not _blank(said)} == {"1", "2", "3"}
        elif lineno == 4:
            ok = ok and (not nothing or states == {"不做"})
        if not ok:
            missing.append(f"第 {lineno} 行 {human}")
    if missing:
        findings.append(_finding(f"HANDOFF-INCOMPLETE: {path.name} 開頭四行白板缺少或未填：{'、'.join(missing)}（第 2 行要分別寫出 P1、P2、P3 的內容；只有狀態是「不做」時，下一步才可以寫「無」）", "其他三行"))

    if latest_comment_date:
        latest = parse_stamp(latest_comment_date, whole=True)
        if latest is None:
            findings.append(f"HANDOFF-STALE: 無法判斷白板是否過期，--latest-comment-date 必須是 YYYY-MM-DD HH:MM 或 YYYY-MM-DD，收到 {latest_comment_date!r}。帶 Z 或時區偏移的時間，要先換算成白板的時區再傳入")
        elif stamp is None or latest.newer_than(stamp):
            findings.append(
                f"HANDOFF-STALE: {path.name} 的白板日期是 {stamp or '未填'}，最新留言是 {latest}。"
                "白板已過期：先依最新留言更新四行白板，並向決策者確認後才能繼續"
            )
        elif stamp.time is None and not unread_time and latest.time is not None and latest.date == stamp.date:
            findings.append(f"HANDOFF-STALE: {path.name} 的白板只寫日期 {stamp}，同一天 {latest.time:%H:%M} 有新留言，無法判斷先後。"
                            "先確認白板已包含這則留言，再把狀態行改成 YYYY-MM-DD HH:MM")
    return findings


# ---------------------------------------------------------------- CLI

def _folder_guide(glob: str) -> str:
    """The README.md directly in a glob's fixed base folder. It is that folder's guide, not a spec or a delivery."""
    parts = Path(glob).parts
    fixed = next((i for i, part in enumerate(parts) if re.search(r"[*?\[]", part)), None)
    return "" if fixed is None else Path(*parts[:fixed], "README.md").as_posix()


def _glob_covers(glob: str, path: str) -> bool:
    """Would this glob match the path? Needs no file, so a deleted spec is seen too. Wider than glob: * also crosses folders."""
    return path != _folder_guide(glob) and fnmatch.fnmatchcase(path, Path(glob).as_posix().replace("**/", "*"))


def _glob_files(repo: Path, globs: Any, changed: set[str] | None = None) -> list[Path]:
    """Files matched by the globs, limited to changed paths when given."""
    seen: dict[Path, None] = {}
    for g in filter(_usable_glob, globs if isinstance(globs, list) else []):  # the others are reported by check_config_schema
        guide = _folder_guide(str(g))
        for p in sorted(repo.glob(str(g))):
            rel = p.relative_to(repo).as_posix()
            if p.is_file() and rel != guide and (changed is None or rel in changed):
                seen[p] = None
    return list(seen)


def _changed_paths(text: str) -> set[str]:
    return {re.sub(r"^(?:\./)+", "", l.strip()) for l in text.splitlines() if l.strip()}


# ---------------------------------------------------------------- plain-language summary for one sticky comment

EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")
SUMMARY_MAX_ITEMS = 20


def safe_text(text: str) -> str:
    """Quoted project text on one line. It must not become a mention, a link, or HTML in the rendered Markdown."""
    text = EMOJI_RE.sub("", " ".join(text.split()))[:500]
    for raw, safe in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ("[", "\\["), ("`", "'"), ("@", "＠")):
        text = text.replace(raw, safe)
    return text


def _summary_line(finding: str, repo: Path) -> str:
    """One finding as a list item."""
    cid, _, reason = finding.partition(": ")
    if not reason:
        cid, reason = "", finding
    reason = safe_text(reason.replace(str(repo) + os.sep, ""))
    return f"- {reason}" + (f"（代號 `{cid}`）" if cid else "")


def _summary_items(findings: list[str], repo: Path) -> list[str]:
    lines = [_summary_line(f, repo) for f in findings[:SUMMARY_MAX_ITEMS]]
    if len(findings) > SUMMARY_MAX_ITEMS:
        lines.append(f"- 另有 {len(findings) - SUMMARY_MAX_ITEMS} 項，請看執行紀錄")
    return lines


def render_handoff_summary(findings: list[str], repo: Path, latest_comment_date: str = "") -> str:
    lines = ["<!-- pm-handoff-gate -->", f"## 交接白板檢查：{'未通過' if findings else '通過'}", ""]
    if not findings:
        lines += ["開頭四行白板都已填寫，下列項目通過：", "", "- 狀態與日期", "- 目標與三個 P", "- 已定案決定", "- 下一步"]
        lines.append("- 白板日期不早於最新留言" if latest_comment_date else "- 目前沒有留言，不需要比對日期")
        return "\n".join(lines) + "\n"
    # The clock of this host may be in another timezone than the board, so the only time to offer is the one of the comment it answers.
    stamp = parse_stamp(latest_comment_date, whole=True) or "YYYY-MM-DD HH:MM"
    lines += ["缺少或過期的項目：", "", *_summary_items(findings, repo), "",
              "請把下列四行貼到內文最前面，換成實際內容後存檔，檢查會自動重跑：", "",
              "```", f"狀態：待評估 {stamp}",
              "目標與三個 P：P1 待補；P2 待補；P3 待補", "已定案決定：無", "下一步：待補", "```", "",
              "P1 寫帶數字的成功指標，P2 用自己的話重述目標，P3 寫依據文件的位置，下一步寫誰要做什麼。",
              "時間寫更新白板的時間，用專案所在時區，不可早於最新留言。",
              f"狀態只能是下列其中一個：{'、'.join(HANDOFF_STATES)}。"]
    return "\n".join(lines) + "\n"


def render_gate_summary(out: dict[str, Any], repo: Path) -> str:
    gate_b = out.get("gate_b")
    hygiene = list(out.get("config_findings", [])) + (gate_b["findings"] if gate_b else [])
    sections = [
        ("檔案衛生與設定", any(k in out for k in ("config_findings", "gate_b")), hygiene),
        ("三個 P 規格", "gate_a" in out, out.get("gate_a", [])),
        ("交付物與獨立盲審", "gate_c" in out, out.get("gate_c", [])),
        ("錯誤紀錄", "gate_d" in out, out.get("gate_d", [])),
        ("CI 安全", "ci_findings" in out, out.get("ci_findings", [])),
    ]
    if "handoff" in out:
        sections.append(("交接白板", True, out["handoff"]))
    small = out.get("small_fix")
    skipped = ("三個 P 規格", *(() if small["review"] else ("交付物與獨立盲審",))) if small and small["applies"] else ()
    lines = ["<!-- pm-gate-summary -->", f"## 合併前檢查：{'通過' if out.get('ok') else '未通過'}", "", "| 項目 | 結果 |", "| --- | --- |"]
    for title, ran, findings in sections:
        lines.append(f"| {title} | {'未通過' if findings else '未執行' if not ran else '不要求（小修）' if title in skipped else '通過'} |")
    if small and not small["applies"]:
        lines += ["", f"PR 說明寫了小修，但{safe_text(small['reason'])}，所以照一般變更檢查。"]
    elif small and small["review"]:
        lines += ["", f"這是小修，不用寫規格。但{safe_text(small['review'])}，所以仍要另一家的模型或另一個人的正式審查。"]
    for title, _ran, findings in sections:
        if findings:
            lines += ["", f"### {title}：未通過的原因", "", *_summary_items(findings, repo)]
    if not out.get("ok"):
        lines += ["", "推送修正、編輯 PR 說明或送出審查後，檢查會自動重跑並更新這則留言。"]
    return "\n".join(lines) + "\n"


def _finish(args: argparse.Namespace, out: dict[str, Any], repo: Path, ok: bool) -> int:
    """Print the JSON result, write the optional summary, and return the exit code."""
    out["ok"] = ok
    if args.summary_md and "handoff_skipped" not in out:  # no file, so the workflow leaves no comment on the old issue
        if out.get("gate") == "handoff" and "handoff" in out:
            text = render_handoff_summary(out["handoff"], repo, args.latest_comment_date)
        else:
            text = render_gate_summary(out, repo)
            if out.get("gate") == "handoff":  # stopped before the whiteboard was read
                text = text.replace("<!-- pm-gate-summary -->", "<!-- pm-handoff-gate -->", 1)
        path = Path(args.summary_md)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def _log_events(log_path: str, project: Any, gate: str, findings: list[str], extra: list[dict]) -> None:
    """Append one record per check of the executed gate (catch, waiting or pass), plus optional spec and delivery records.

    change names the PR, so the weekly audit counts one mistake once however often the PR is checked.
    """
    if not log_path:
        return
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    caught: dict[str, str] = {}
    for f in findings:
        cid = f.split(":", 1)[0]
        if f not in (WAITING_FOR_REVIEW, REVIEW_OUTDATED):
            caught.setdefault("GATE-B-CONFIG-SCHEMA" if cid.startswith("CFG-") else cid, f)
    caught_items = {(f.split(":", 1)[0], item) for f in findings if f not in (WAITING_FOR_REVIEW, REVIEW_OUTDATED) for item in getattr(f, "items", ())}
    waiting = {f.split(":", 1)[0] for f in (WAITING_FOR_REVIEW, REVIEW_OUTDATED) if f in findings}
    change = {"change": _pr_key()} if _pr_key().startswith("refs/pull/") else {}
    records = []
    for cid, (g, cat) in CHECKS.items():
        if g != gate:
            continue
        missed = "waiting" if cid in waiting else "pass"
        rec = {"ts": ts, "project": project, "gate": gate, "check_id": cid, "category": cat, **change, "result": "catch" if cid in caught else missed}
        if cid in caught:
            rec["detail"] = caught[cid]
        if cid in CHECK_ITEMS:
            rec["items"] = {item: "catch" if (cid, item) in caught_items else missed for item in CHECK_ITEMS[cid]}
        records.append(rec)
    records += [{"ts": ts, "project": project, "gate": gate, **change, **e} for e in extra]
    path = Path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="pm-gate v4: cross-project hard-gate engine")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--config", default="", help="project.yaml path (default: <repo>/project.yaml when present)")
    ap.add_argument("--gate", choices=["all", "1", "2", "3", "4", "ci", "config", "handoff"], default="all")
    ap.add_argument("--spec", action="append", default=[], help="Spec file for Gate 1 (repeatable); adds to gates.spec_globs")
    ap.add_argument("--lock", default="", help="Triangle Invalidation lockfile for a single --spec")
    ap.add_argument("--refresh-lock", action="store_true", help="Re-attest P1 and P2, then rewrite the lockfile")
    ap.add_argument("--handoff", default="", help="Handoff note or exported ticket text; checks its top 4-line whiteboard")
    ap.add_argument("--latest-comment-date", default="", help="YYYY-MM-DD HH:MM (or YYYY-MM-DD) of the newest comment, already in the whiteboard's timezone; a value with Z or an offset fails")
    ap.add_argument("--issue-created", default="", help="YYYY-MM-DD on which the issue was opened, in the whiteboard's timezone; with gates.handoff_since, older issues are skipped")
    ap.add_argument("--diff-files", default="", help="File with one changed repo path per line; limits spec, delivery and report globs to these files")
    ap.add_argument("--base", default="", help="Commit or branch this change will be merged into; with --diff-files, Gate 4 compares the error log with it")
    ap.add_argument("--pr-body", default="", help="PR description text file, used by gates.require_pr_spec, gates.require_pr_review, small fixes and approvals of gate settings")
    ap.add_argument("--pr-reviews", default="", help="JSON file with the PR's head commit and its formal reviews; format in check_pr_review")
    ap.add_argument("--summary-md", default="", help="Write a plain-language Markdown summary for one sticky comment")
    ap.add_argument("--log-jsonl", default="", help="Append structured check events for weekly_audit.py")
    args = ap.parse_args(argv)

    gate = args.gate
    repo = Path(args.repo).resolve()
    cfg_path = Path(args.config) if args.config else repo / "project.yaml"
    cfg_text = cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else ""
    if args.config and not cfg_path.is_file():
        return _finish(args, {"gate": gate, "config_findings": [f"CFG-MISSING: 找不到設定檔 {args.config}"]}, repo, False)
    # A missing input file must fail. Treating it as empty would silently skip the PR checks.
    missing_inputs = [f"CFG-MISSING: 找不到 {flag} 指定的檔案 {value}" for flag, value in
                      (("--diff-files", args.diff_files), ("--pr-body", args.pr_body), ("--pr-reviews", args.pr_reviews))
                      if value and not Path(value).is_file()]
    fork_point = merge_base(repo, args.base) if args.base else ""
    if args.base and not fork_point:
        missing_inputs.append(f"CFG-MISSING: 找不到 --base 指定的版本 {args.base}，或它和目前版本沒有共同的起點")
    if missing_inputs:
        return _finish(args, {"gate": gate, "config_findings": missing_inputs}, repo, False)
    cfg_findings = check_config_schema(cfg_text)
    if any(f.startswith("CFG-MALFORMED") for f in cfg_findings):
        return _finish(args, {"gate": gate, "config_findings": cfg_findings}, repo, False)
    cfg = parse_simple_yaml(cfg_text)
    gates = _gates(cfg)
    project = cfg.get("project")
    changed = _changed_paths(_read(Path(args.diff_files))) if args.diff_files else None
    pr_body = _own_words(_read(Path(args.pr_body))) if args.pr_body else ""

    out: dict[str, Any] = {"project": project, "gate": gate}
    log: list[tuple[str, list[str], list[dict[str, Any]]]] = []  # (gate, findings, spec and delivery records)
    ok = True
    small = small_fix(pr_body, changed, gates)
    if small:
        out["small_fix"] = small
    is_small = bool(small and small["applies"])
    review_required = gates.get("require_pr_review") is True and bool(args.pr_body)
    if small and is_small:
        small["review"] = small_fix_review(changed or set(), repo, fork_point) if review_required else ""

    # Gates 1 and 3 read the folders and patterns, so a wrong one must not look like "nothing to check".
    shown = cfg_findings if gate in ("all", "2", "config") else [f for f in cfg_findings if gate in ("1", "3") and f.startswith("CFG-BAD-TYPE")]
    if shown or gate in ("all", "2", "config"):
        out["config_findings"] = shown
        ok = ok and not shown

    if gate in ("all", "1"):
        ssot_dirs = list(map(str, cfg["ssot_dirs"])) if isinstance(cfg.get("ssot_dirs"), list) else None
        specs = [(Path(s), Path(args.lock) if args.lock and len(args.spec) == 1 else _lock_of(Path(s))) for s in args.spec]
        # Refreshing one named spec must not confirm the others.
        specs = list({p.resolve(): (p, lock) for p, lock in reversed(specs)}.values())[::-1]
        named = {p.resolve() for p, _ in specs}  # checked once, even when the globs match them too
        spec_files = [] if specs and args.refresh_lock else [p for p in _glob_files(repo, gates.get("spec_globs"), changed) if p.resolve() not in named]
        require_spec = gates.get("require_pr_spec") is True and bool(args.pr_body) and not specs and not spec_files and not is_small
        if require_spec:
            spec_files = specs_mentioned(pr_body, _glob_files(repo, gates.get("spec_globs")), repo)
        specs += [(p, _lock_of(p)) for p in spec_files]
        results = [analyze_spec(p, repo, lock_path=lk, refresh_lock=args.refresh_lock, ssot_dirs=ssot_dirs) for p, lk in specs]
        missing_spec: list[str] = []
        if require_spec and not results:
            if field(pr_body, L_SUCCESS) is not None or field(pr_body, L_GOAL) is not None:
                results = [analyze_spec_text(pr_body, PR_NAME, repo, repo, inside_only=True, ssot_dirs=ssot_dirs)]
            else:
                missing_spec = [f"GATE-A-MISSING-SPEC: 本次變更缺少符合三個 P 的規格文件（請在設定的規格資料夾新增規格，或在變更說明中連結既有規格檔）。{SHOWN_HINT}"]
        stale = stale_specs([p for p in _glob_files(repo, gates.get("spec_globs")) if p not in spec_files and p.resolve() not in named], repo, changed) if changed else []
        settings = check_settings_change(changed or set(), pr_body)
        out["gate_a"] = missing_spec + [f for r in results for f in r["findings"]] + stale + settings
        out["gate_a_specs"] = [{"spec": r["spec"], "risk_tier": r["risk_tier"], "findings": len(r["findings"])} for r in results]
        ok = ok and not out["gate_a"]
        if results or out["gate_a"]:
            log.append(("1", out["gate_a"], [
                {"event": "spec", "spec": key, "risk_tier": r["risk_tier"], "escalated": r["escalated"]}
                for r, key in zip(results, [os.path.relpath(p.resolve(), repo).replace(os.sep, "/") for p, _ in specs] or [_pr_key()])
            ]))

    if gate in ("all", "2"):
        gate_b = check_gate_b(repo, cfg)
        out["gate_b"] = gate_b
        ok = ok and not gate_b["findings"]
        # Counted in the weekly audit, because it had no spec and maybe no review.
        log.append(("2", gate_b["findings"] + cfg_findings, [{"event": "small_fix", "delivery": _pr_key()}] if is_small else []))

    if gate in ("all", "3"):
        pm_reports = _glob_files(repo, gates.get("pm_report_globs"), changed)
        deliveries = _glob_files(repo, gates.get("delivery_globs"), changed)
        review_pr = review_required and not is_small
        gate_c, people = [], {"builder": "", "reviewer": ""}
        if review_pr or (small and small.get("review")):  # the card of a small fix replaces the evidence and the closing notes, not the review
            gate_c, people = check_pr_review(pr_body, _read(Path(args.pr_reviews)) if args.pr_reviews else "")
        records: list[dict[str, Any]] = []
        for p in dict.fromkeys(pm_reports + deliveries):
            found, numbers = analyze_delivery(p, p in pm_reports, p in deliveries)
            gate_c += found
            records += [{"delivery": p.relative_to(repo).as_posix(), **people, **numbers}] if p in deliveries else []
        if review_pr and not deliveries:  # the description stands in for the delivery file
            text = _drop_empty_fields(pr_body)
            found, numbers = _closing(PR_NAME, text)
            gate_c += ([] if pm_reports else _proof_findings(PR_NAME, text)) + found
            records.append({"delivery": _pr_key(), **people, **numbers})
        out["gate_c"] = gate_c
        ok = ok and not gate_c
        if pm_reports or deliveries or review_pr or (small and small.get("review")) or gate_c:
            log.append(("3", gate_c, [{"event": "delivery", **r} for r in records]))

    if gate in ("all", "4"):
        out["gate_d"], rows = check_error_log(repo / _error_log_path(gates), repo, changed, error_log_before(repo, fork_point) if fork_point else "")
        ok = ok and not out["gate_d"]
        if rows or out["gate_d"]:
            log.append(("4", out["gate_d"], []))

    if gate in ("all", "ci"):
        ci_findings: list[str] = []
        wf_dir = repo / ".github" / "workflows"
        for wf in sorted(wf_dir.glob("*.y*ml")) if wf_dir.is_dir() else []:
            ci_findings += [f.replace(": ", f": {wf.name}：", 1) for f in workflow_problems(_read(wf))]
        out["ci_findings"] = ci_findings
        ok = ok and not ci_findings

    if gate == "handoff" and args.handoff and opened_before_start(args.issue_created, gates.get("handoff_since")):
        out["handoff"], out["handoff_skipped"] = [], f"議題在 {args.issue_created} 開立，早於起算日期 {gates['handoff_since']}，不檢查"
    elif args.handoff or gate == "handoff":
        handoff = check_handoff(Path(args.handoff), args.latest_comment_date) if args.handoff else [_finding("HANDOFF-INCOMPLETE: --gate handoff 需要搭配 --handoff <檔案>", *CHECK_ITEMS["HANDOFF-INCOMPLETE"])]
        out["handoff"] = handoff
        ok = ok and not handoff
        log.append(("handoff", handoff, []))

    for gate_id, findings, events in log:  # written last, because a delivery counts only when every executed gate let it through
        _log_events(args.log_jsonl, project, gate_id, findings, [{**e, "passed": ok} if "delivery" in e else e for e in events])
    return _finish(args, out, repo, ok)


if __name__ == "__main__":
    sys.exit(main())
