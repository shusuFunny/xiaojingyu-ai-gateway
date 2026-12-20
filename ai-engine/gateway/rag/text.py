# 此模块负责把文档拆成带来源的切片，并提供中英文分词与本地打分。
# 分词供 BM25 与本地特征排序共用，向量额外使用少量明确的同义特征。
from collections import Counter
from hashlib import sha256
from io import BytesIO
from math import log, sqrt
from pathlib import PurePath
import re

from pypdf import PdfReader

from ..control import GatewayError


WORDS = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*|[\u3400-\u9fff]+")
HEAD = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*$")
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})")
BREAKS = ("\n\n", "\n", "。", "！", "？", ".", "!", "?", "；", ";", " ")
ALIASES = (
    ("password reset", "reset password", "recover password", "找回密码", "重置密码", "忘记密码"),
    ("heartbeat", "keep alive", "keepalive", "心跳", "保活"),
    ("request timeout", "timed out", "请求超时", "等待超时", "响应超时"),
    ("backup", "snapshot", "备份", "快照"),
    ("credential", "api key", "访问密钥", "访问凭证"),
)


def terms(value):
    tokens = []
    for word in WORDS.findall(value.lower()):
        if word.isascii():
            tokens.append(word)
        else:
            tokens.extend(word)
            tokens.extend(word[i : i + 2] for i in range(len(word) - 1))
    return tokens


def vector(value):
    text = value.lower()
    counts = Counter(terms(text))
    for token in list(counts):
        if token.isalpha() and token.isascii() and len(token) > 4 and token.endswith("s"):
            counts[token[:-1]] += 0.5
    for i, aliases in enumerate(ALIASES):
        if any(alias in text for alias in aliases):
            # 同义词共用特征桶，但原词仍保留，以便区分接近而不同的问题。
            counts[f"@alias{i}"] = 24

    result = [0.0] * 256
    for token, count in counts.items():
        code = sha256(token.encode()).digest()
        result[code[0]] += (1 + log(count)) * (1 if code[1] % 2 else -1)
    length = sqrt(sum(x * x for x in result))
    return [x / length for x in result] if length else result


def markdown(text):
    stack = []
    lines = []
    fence = None
    for line in text.splitlines(keepends=True):
        marker = FENCE.match(line)
        if marker:
            run = marker[1]
            if fence is None:
                fence = run
            elif run[0] == fence[0] and len(run) >= len(fence):
                fence = None
            lines.append(line)
            continue
        match = HEAD.match(line.rstrip("\n")) if fence is None else None
        if match:
            yield "".join(lines), " > ".join(title for _, title in stack), None
            level, title = len(match[1]), re.sub(r"\s+#+\s*$", "", match[2]).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            lines = [line]
        else:
            lines.append(line)
    yield "".join(lines), " > ".join(title for _, title in stack), None


def sections(raw, filename):
    suffix = PurePath(filename).suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(BytesIO(raw))
        if reader.is_encrypted:
            raise GatewayError(400, "ENCRYPTED_PDF")
        for n, page in enumerate(reader.pages, 1):
            yield page.extract_text() or "", f"第 {n} 页", n
        return
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        raise GatewayError(400, "INVALID_TEXT_ENCODING") from exc
    if suffix == ".md":
        yield from markdown(text)
    else:
        yield text, None, None


def split(text, size, overlap):
    start = 0
    while start < len(text):
        stop = min(len(text), start + size)
        if stop < len(text):
            # 太早的分隔符会导致切片退化为极短碎片，因此只从窗口后部挑选断点。
            lower = start + max(overlap + 1, size // 2)
            for separator in BREAKS:
                found = text.rfind(separator, lower, stop)
                if found >= 0:
                    stop = found + len(separator)
                    break
        value = text[start:stop].strip()
        if value:
            yield value
        if stop == len(text):
            break
        start = stop - overlap


def parse(raw, filename, size, overlap):
    result = []
    for section, path, page in sections(raw, filename):
        for content in split(section, size, overlap):
            result.append(dict(
                content=content, section_path=path[:255] if path else None,
                page_no=page, token_count=len(terms(content)),
            ))
    if not result:
        code = "EMPTY_OR_SCANNED_PDF" if filename.lower().endswith(".pdf") else "EMPTY_DOCUMENT"
        raise GatewayError(400, code)
    return result


def bm25(query, rows, count):
    search = set(terms(query))
    if not rows or not search:
        return {}
    documents = {row["id"]: Counter(terms(row["content"])) for row in rows}
    avg = sum(sum(item.values()) for item in documents.values()) / len(documents) or 1
    frequencies = Counter(word for doc in documents.values() for word in search & doc.keys())
    idf = {word: log(1 + (len(documents) - hits + 0.5) / (hits + 0.5))
           for word, hits in frequencies.items()}
    scores = {}
    for key, tokens in documents.items():
        normal = 1.5 * (0.25 + 0.75 * sum(tokens.values()) / avg)
        score = sum(idf[word] * tokens[word] * 2.5 / (tokens[word] + normal)
                    for word in sorted(search & tokens.keys()))
        if score > 0:
            scores[key] = score
    ordered = sorted(scores, key=lambda key: (-scores[key], key))[:count]
    return {key: (rank, scores[key]) for rank, key in enumerate(ordered, 1)}


def local_rerank(query, hits):
    query_tokens = set(terms(query))
    for hit in hits:
        tokens = terms(hit["content"])
        positions = [i for i, word in enumerate(tokens) if word in query_tokens]
        coverage = len(query_tokens.intersection(tokens)) / max(1, len(query_tokens))
        phrase = float(query.lower() in hit["content"].lower())
        semantic = max(0, min(1, hit["vector_score"] or 0))
        density = len(positions) / (positions[-1] - positions[0] + 1) if positions else 0
        hit["rerank_score"] = min(1, 0.48 * coverage + 0.42 * semantic + 0.07 * phrase + 0.03 * density)
