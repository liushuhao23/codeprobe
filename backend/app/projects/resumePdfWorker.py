"""在隔离进程中逐页读取 PDF；所有 PDF 和 OCR 图像都走内存与管道。"""

from io import BytesIO
from json import dumps
from logging import disable, CRITICAL
from os import environ
from re import findall, search
from resource import RLIMIT_AS, RLIMIT_CORE, RLIMIT_CPU, setrlimit
from shutil import which
from subprocess import CalledProcessError, DEVNULL, PIPE, run, TimeoutExpired
from sys import platform, stdin

from pypdf import PdfReader

resumePdfLimit = 5 * 1024 * 1024
resumePageLimit = 8
resumeTextLimit = 14000


def hasText(text: str) -> bool:
    """缺失、乱码或仅有页码的文本不当成成功提取。"""
    return "�" not in text and len(findall(r"[^\W\d_]", text)) >= 12


def readScan(pdf: bytes, page: int) -> str:
    """只渲染对应扫描页，并将内存图片交给本地中文和英文 OCR。"""
    if not which("pdftoppm") or not which("tesseract"):
        return ""
    try:
        image = run(
            ["pdftoppm", "-f", str(page), "-l", str(page), "-singlefile", "-scale-to", "2400", "-png", "-"],
            input=pdf, stdout=PIPE, stderr=DEVNULL, timeout=4, check=True,
        ).stdout
        return run(
            ["tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--psm", "3"],
            input=image, stdout=PIPE, stderr=DEVNULL, timeout=6, check=True,
            env=environ | {"OMP_THREAD_LIMIT": "1"},
        ).stdout.decode("utf-8", errors="replace")
    except (CalledProcessError, OSError):
        return ""


def hasLargeImage(page) -> bool:
    """少量文字加大幅内嵌图片时，可能是电子页眉下方的扫描正文。"""
    resources = page.get("/Resources")
    items = resources.get_object().get("/XObject") if resources else None
    for reference in items.get_object().values() if items else ():
        image = reference.get_object()
        if image.get("/Subtype") == "/Image" and image.get("/Width", 0) >= 600 and image.get("/Height", 0) >= 700:
            return True
    return False


def extractPdf(pdf: bytes) -> dict:
    """解析逐页文本；对可能串栏的版式和 OCR 页标记归属待确认。"""
    if len(pdf) > resumePdfLimit:
        return {"error": "fileTooLarge"}
    if not pdf.startswith(b"%PDF-"):
        return {"error": "invalidPdf"}
    pages = []
    textSize = 0
    with BytesIO(pdf) as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted:
            return {"error": "encryptedPdf"}
        if len(reader.pages) > resumePageLimit:
            return {"error": "tooManyPages"}
        for pageNumber, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            layoutReview = False
            ocrTimedOut = False
            if not hasText(text) or hasLargeImage(page):
                try:
                    scanned = readScan(pdf, pageNumber).strip()
                    if hasText(scanned):
                        text = scanned
                except TimeoutExpired:
                    ocrTimedOut = True
                layoutReview = True
            else:
                layout = page.extract_text(extraction_mode="layout") or ""
                # 不把偶尔出现的日期对齐误判为整页双栏。
                layoutReview = sum(bool(search(r"\S {5,}\S", line)) for line in layout.splitlines()) >= 4
            if not hasText(text):
                text = ""
            textSize += len(text)
            if textSize > resumeTextLimit:
                return {"error": "textTooLong"}
            pages.append({"page": pageNumber, "text": text, "layoutReview": layoutReview, "ocrTimedOut": ocrTimedOut})
    return {"pages": pages}


def main() -> None:
    """进程只输出固定错误或解析结果，不输出文档诊断和原始异常。"""
    disable(CRITICAL)
    setrlimit(RLIMIT_CORE, (0, 0))
    setrlimit(RLIMIT_CPU, (24, 24))
    if platform == "linux":
        setrlimit(RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    try:
        result = extractPdf(stdin.buffer.read(resumePdfLimit + 1))
    except MemoryError:
        result = {"error": "parseLimit"}
    except Exception:
        result = {"error": "invalidPdf"}
    print(dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
