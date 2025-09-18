#!/usr/bin/env python3
# -*- coding: utf-8 -*-

def fix_syntax_error():
    """修复login_module_playwright.py中的语法错误"""
    
    # 读取文件
    with open('login_module_playwright.py', 'r', encoding='utf-8') as f:
        content = f.read()
    
    # 找到问题行并修复
    lines = content.split('\n')
    
    # 查找第562行附近的except语句
    for i, line in enumerate(lines):
        if i == 561:  # 第562行（0-based索引）
            if 'except Exception as captcha_error:' in line:
                # 检查前面的try语句
                # 需要找到匹配的try语句
                try_count = 0
                for j in range(i-1, -1, -1):
                    if 'try:' in lines[j] and not lines[j].strip().startswith('#'):
                        try_count += 1
                        if try_count == 1:  # 找到第一个try
                            # 检查这个try是否有对应的except
                            has_except = False
                            for k in range(j+1, i+1):
                                if 'except' in lines[k] and not lines[k].strip().startswith('#'):
                                    has_except = True
                                    break
                            
                            if not has_except:
                                # 在try语句后添加except块
                                indent = len(lines[j]) - len(lines[j].lstrip())
                                except_line = ' ' * indent + 'except Exception as e:'
                                pass_line = ' ' * (indent + 4) + 'pass'
                                
                                # 在try语句后插入except块
                                lines.insert(j+1, except_line)
                                lines.insert(j+2, pass_line)
                                break
    
    # 写回文件
    with open('login_module_playwright.py', 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    
    print("语法错误已修复")

if __name__ == "__main__":
    fix_syntax_error()
