"""Anonymization guard (§6.4): what a model reads must not name real cases.

Real company, country, authority or law names would let a model recall how actual cases
ended and contaminate the experiment. Scenarios use code names such as "third country X"
and "rule R-46"; this list catches the obvious slips, it is not a proof of anonymity.
"""

import json
import re

# Case-sensitive acronyms and names, matched as whole tokens (letters, digits, "_" bound).
TOKENS = (
    "EU",
    "EEA",
    "GDPR",
    "EDPB",
    "DPC",
    "SCC",
    "SCCs",
    "USA",
    "US",
    "PRC",
    "UK",
    "Meta",
    "CJEU",
)
# Case-insensitive words and phrases.
WORDS = (
    "tiktok",
    "bytedance",
    "facebook",
    "instagram",
    "ai act",
    "european",
    "europe",
    "ireland",
    "irish",
    "china",
    "chinese",
    "singapore",
    "united states",
    "america",
    "schrems",
    "privacy shield",
)
# Chinese names of the same.
HANZI = (
    "欧盟",
    "欧洲",
    "爱尔兰",
    "中国",
    "美国",
    "新加坡",
    "字节跳动",
    "抖音",
    "脸书",
    "通用数据保护条例",
    "人工智能法",
    "数据保护委员会",
)

BOUND = r"(?<![A-Za-z0-9_]){}(?![A-Za-z0-9_])"
PATTERN = re.compile(
    "|".join(
        [BOUND.format(re.escape(t)) for t in TOKENS]
        + [BOUND.format("(?i:" + re.escape(w) + ")") for w in WORDS]
        + [re.escape(h) for h in HANZI]
    )
)


def leaks(content) -> list[str]:
    """Real-world names found in a string or JSON-serialisable object, sorted and unique."""
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    return sorted({m.group(0) for m in PATTERN.finditer(text)})
