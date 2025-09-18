import sys
import os
sys.path.append(os.path.abspath('.'))

# 尝试导入相关模块
try:
    from 主界面 import MainWindow
    print('成功导入 MainWindow 类')
except Exception as e:
    print(f'导入 MainWindow 失败: {str(e)}')

try:
    from playwright_product_uploader import PlaywrightProductUploader
    print('成功导入 PlaywrightProductUploader 类')
except Exception as e:
    print(f'导入 PlaywrightProductUploader 失败: {str(e)}')

# 测试我们添加的功能
try:
    uploader = PlaywrightProductUploader()
    # 检查我们添加的信号是否存在
    if hasattr(uploader, 'browser_closed_signal'):
        print('browser_closed_signal 信号已正确定义')
    else:
        print('browser_closed_signal 信号未定义')
    
    # 检查我们添加的方法是否存在
    if hasattr(uploader, '_check_browser_closed'):
        print('_check_browser_closed 方法已正确定义')
    else:
        print('_check_browser_closed 方法未定义')
except Exception as e:
    print(f'创建 PlaywrightProductUploader 实例失败: {str(e)}')