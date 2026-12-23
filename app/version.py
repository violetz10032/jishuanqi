"""版本信息。

ENGINE_VERSION 会写入每一份核算快照，用于追溯"该结果由哪一版引擎算出"。
任何影响金额结果的算法改动都必须同时提升 ENGINE_VERSION。
"""

APP_NAME = "执行款核算与分配工具"
APP_VERSION = "1.0.0"
ENGINE_VERSION = "1.0.0-2024"
SCHEMA_VERSION = 1
