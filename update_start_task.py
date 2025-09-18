import os
import chardet

def update_start_task():
    # 使用二进制模式读取文件
    with open(r'c:\Users\Administrator\Desktop\测试文件\主界面.py', 'rb') as f:
        raw_content = f.read()
    
    # 检测文件编码
    result = chardet.detect(raw_content)
    encoding = result['encoding'] or 'utf-8'
    print(f"检测到文件编码: {encoding}")
    
    # 使用检测到的编码解码内容
    try:
        main_content = raw_content.decode(encoding)
    except UnicodeDecodeError:
        # 如果失败，尝试使用忽略错误模式
        main_content = raw_content.decode(encoding, errors='replace')
    
    # 读取临时文件中的新方法内容
    with open(r'c:\Users\Administrator\Desktop\测试文件\temp_start_task.py', 'r', encoding='utf-8') as f:
        new_task_content = f.read()
    
    # 查找start_task方法的开始和结束位置
    start_pattern = 'def start_task(self):\n        """启动自动上品任务（使用Playwright实现）"""'
    end_pattern = 'def _async_start_upload(self, groups, config):'
    
    start_index = main_content.find(start_pattern)
    end_index = main_content.find(end_pattern, start_index)
    
    if start_index != -1 and end_index != -1:
        # 构建新的文件内容
        new_content = main_content[:start_index] + new_task_content + main_content[end_index:]
        
        # 写入更新后的内容
        with open(r'c:\Users\Administrator\Desktop\测试文件\主界面.py', 'w', encoding=encoding) as f:
            f.write(new_content)
        
        print("start_task方法已成功更新")
    else:
        print(f"未找到匹配的start_task方法。start_index: {start_index}, end_index: {end_index}")
        # 输出部分内容以调试
        print("文件前1000个字符:")
        print(main_content[:1000])

if __name__ == "__main__":
    update_start_task()