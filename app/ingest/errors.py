"""入库流程的错误类型。"""


class PermanentIngestError(Exception):
    """不可重试的失败：直接置为 failed，不延迟重投。"""


class ParseError(Exception):
    """解析失败，可重试（worker 会按重试策略延迟重投）。"""
