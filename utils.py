import os
import time
import random
import tempfile
import logging
from datetime import datetime

# 全局临时目录配置
GLOBAL_TEMP_DIR = None

# 创建全局临时目录
def init_global_temp_dir():
    """在程序启动时创建全局共享的临时目录"""
    global GLOBAL_TEMP_DIR
    # 使用程序所在目录下的子目录作为临时目录，避免系统自动清理
    program_dir = os.path.dirname(os.path.abspath(__file__))
    temp_base_dir = os.path.join(program_dir, "GlobalTempDir")
    
    # 创建基础目录（如果不存在）
    os.makedirs(temp_base_dir, exist_ok=True)
    
    # 创建唯一的临时子目录
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    random_str = ''.join(random.choices('abcdefghijklmnopqrstuvwxyz0123456789', k=6))
    GLOBAL_TEMP_DIR = os.path.join(temp_base_dir, f"session_{timestamp}_{random_str}")
    
    os.makedirs(GLOBAL_TEMP_DIR, exist_ok=True)
    logging.info(f"已创建全局共享临时目录: {GLOBAL_TEMP_DIR}")
    
    # 写入心跳文件，防止系统清理
    keep_alive_file = os.path.join(GLOBAL_TEMP_DIR, "keep_alive.txt")
    with open(keep_alive_file, 'w') as f:
        f.write(f"创建时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")