import shutil
import time
import re
import sys
from datetime import datetime
from collections import defaultdict
import asyncio
import os
from urllib.parse import urlparse

# 使用PyQt的QObject和信号
from PyQt5.QtCore import QObject, pyqtSignal

# 使用Playwright替代Selenium
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError

# 确保中文正常显示
import io
import logging

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

class ProductUploaderPlaywright(QObject):
    # 定义信号
    upload_progress = pyqtSignal(int, str)
    upload_complete = pyqtSignal(bool, str)
    status_updated = pyqtSignal(str)
    
    def __init__(self):
        super().__init__()  # 调用QObject的构造函数
        # 基础配置（不再硬编码路径，而是从外部传入的config参数中获取）
        self.playwright = None
        self.browser = None
        self.context = None  # 新增context属性，用于持久化会话
        self.page = None
        self.is_running = False
        self.retry_attempts = 3
        self.config = {
            "backend_url": "https://oz.wayrine.cn/Index/index.html",
            "default_username": "13333330005",
            "upload_hours": (9, 21),
            "products_per_hour": 8,
            "batch_size": 8,
            "headless_mode": False,
            "manual_login_timeout": 900,
            "normal_check_interval": 5,
            "fast_check_interval": 0.5,
            "popup_load_delay": 5,
            "xpaths": {
                # 基础登录元素
                "login_username": "//input[@name='username' or @id='username']",
                "login_password": "//input[@name='password' or @id='password']",
                "login_verify_code": "//input[@name='verify_code' or @id='verify_code']",
                "login_button": "//button[contains(text(),'登录') or @type='submit']",
                "login_success_indicator": "//*[contains(text(),'欢迎回来') or @id='user_info']",
                # 上传操作元素
                "upload_button_first": "//*[@id='side-menu']/li[6]/a/span[1]",
                "upload_button_second": "//*[@id='side-menu']/li[6]/ul/li[1]/a/span",
                "target_iframe": "//div[@id='content-main']/iframe[2]",
                "inner_iframe_xpath": "//div[@class='layui-layer-content']/iframe",
                "add_button": "//*[contains(@id,'add')]/i",  # 优化add按钮定位，增加容错
                "shop_select": "//select[@id='appid']",
                "product_id": "//*[@id='skulist']",
                "submit_button": "//*[@id='ensure']",
                "submit_button_icon": "//*[@id='ensure']/i",
                # 错误消息
                "error_message": "//*[contains(text(),'错误') or contains(text(),'失败') or contains(text(),'异常')]",
                # 表格元素
                "table_xpath": "//*[@id='dataTable']",
                "table_row": "//*[@id='dataTable']//tbody/tr",
                "table_cell": "//*[@id='dataTable']//tbody/tr/td",
                # 分页元素
                "pagination": "//*[@id='dataTable_paginate']"
            },
            # 店铺相关配置
            "products_per_shop_per_hour": 8
        }
        
        # 确保文件夹存在的方法
        self.ensure_directories()

    def log(self, message):
        """日志记录方法，可被外部重定向"""
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        log_message = f"[{timestamp}] {message}"
        print(log_message)
        
        # 如果有日志文件夹配置，写入日志文件
        if hasattr(self, 'config') and self.config.get('log_folder'):
            log_folder = self.config['log_folder']
            try:
                os.makedirs(log_folder, exist_ok=True)
                log_file = os.path.join(log_folder, f"upload_log_{datetime.now().strftime('%Y%m%d')}.txt")
                with open(log_file, 'a', encoding='utf-8') as f:
                    f.write(log_message + '\n')
            except Exception as e:
                print(f"写入日志文件失败: {str(e)}")

    def ensure_directories(self):
        """确保必要的目录存在"""
        if hasattr(self, 'config'):
            # 确保上传SKU文件夹存在
            if self.config.get('uploaded_sku_folder'):
                os.makedirs(self.config['uploaded_sku_folder'], exist_ok=True)
            
            # 确保已处理文件夹存在
            if self.config.get('processed_folder'):
                os.makedirs(self.config['processed_folder'], exist_ok=True)
            
            # 确保日志文件夹存在
            if self.config.get('log_folder'):
                os.makedirs(self.config['log_folder'], exist_ok=True)

    async def init_browser(self, user_data_dir=None):
        """初始化浏览器，支持传入用户数据目录，实现严格的单例复用"""
        try:
            # 严格检查是否已有未关闭的浏览器实例 - 防止重复创建
            if hasattr(self, 'browser') and self.browser:
                try:
                    # 尝试访问browser的is_closed方法或属性来检查状态
                    is_closed = getattr(self.browser, 'is_closed', lambda: False)() if callable(getattr(self.browser, 'is_closed', None)) else getattr(self.browser, 'is_closed', False)
                    if not is_closed:
                        self.log("✅ 复用已存在的浏览器实例")
                        # 确保page也可用
                        if hasattr(self, 'page'):
                            # 检查page是否有效
                            page_is_closed = getattr(self.page, 'is_closed', lambda: True)() if callable(getattr(self.page, 'is_closed', None)) else True
                            if page_is_closed:
                                try:
                                    if hasattr(self, 'context') and self.context:
                                        self.page = await self.context.new_page()
                                    elif self.browser:
                                        self.page = await self.browser.new_page()
                                    self.log("✅ 已创建新的页面实例")
                                except Exception as e:
                                    self.log(f"⚠️ 复用已有浏览器页面失败，创建新页面: {str(e)}")
                                    # 重新创建整个浏览器实例作为最后的备选
                                    raise Exception(f"页面创建失败，需要重新初始化浏览器: {str(e)}")
                        else:
                            # 如果没有page属性，创建一个
                            if hasattr(self, 'context') and self.context:
                                self.page = await self.context.new_page()
                            elif self.browser:
                                self.page = await self.browser.new_page()
                        return True
                except Exception as e:
                    self.log(f"⚠️ 检查浏览器实例状态时出错: {str(e)}")
            
            # 如果没有有效的浏览器实例，创建新的
            self.log("正在创建浏览器实例: product_uploader")
            self.playwright = await async_playwright().start()
            
            # 浏览器配置
            browser_options = {
                "headless": self.config.get("headless_mode", False),
                "args": [
                    "--start-maximized",
                    "--disable-extensions",
                    "--disable-features=IsolateOrigins,site-per-process",
                    "--disable-blink-features=AutomationControlled"
                ]
            }
            
            # 判断是否使用用户数据目录
            if user_data_dir:
                # 使用持久化上下文模式启动
                self.log(f"使用用户数据目录: {user_data_dir}")
                self.context = await self.playwright.chromium.launch_persistent_context(
                    user_data_dir=user_data_dir,
                    **browser_options
                )
                self.browser = self.context.browser()
                self.page = await self.context.new_page()
            else:
                # 传统方式启动浏览器
                self.log("未指定用户数据目录，使用临时会话")
                self.browser = await self.playwright.chromium.launch(**browser_options)
                self.page = await self.browser.new_page()
            
            # 设置用户代理
            user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"
            await self.page.set_extra_http_headers({"User-Agent": user_agent})
            
            # 禁用自动化控制检测
            await self.page.context.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', {
                    get: () => undefined
                });
                Object.defineProperty(navigator, 'languages', {
                    get: () => ['zh-CN', 'zh', 'en']
                });
                Object.defineProperty(navigator, 'plugins', {
                    get: () => [1, 2, 3]
                });
            """)
            
            # 暂不访问后台地址，等待注入Cookie后再访问
            self.log("浏览器初始化成功，等待Cookie注入")
            return True
        except Exception as e:
            self.log(f"❌ 浏览器初始化失败: {str(e)}")
            import traceback
            self.log(traceback.format_exc())
            await self.close()
            return False



    def get_domain_from_url(self, url):
        """从URL中提取域名"""
        from urllib.parse import urlparse
        parsed_url = urlparse(url)
        return parsed_url.netloc

    async def check_login_status(self):
        """强化的登录状态验证，确保浏览器实际处于登录状态"""
        try:
            # 步骤1：检查当前URL是否为登录页（如果是，则肯定未登录）
            login_url = self.config.get("login_url", "https://oz.wayrine.cn/Login/index.html")
            current_url = self.page.url
            
            if login_url in current_url:
                self.log(f"⚠️ 页面仍在登录页，URL={current_url}")
                return False
            
            # 步骤2：尝试访问后台页面并等待加载完成
            try:
                await self.page.wait_for_selector(
                    self.config['xpaths']['login_success_indicator'], 
                    state="visible", 
                    timeout=8000
                )
                self.log(f"✅ 通过主要指标确认登录成功，当前URL={current_url}")
                return True
            except:
                # 步骤3：使用辅助检测 - 只采用最可靠的登录后元素
                reliable_indicators = [
                    "//img[@class='user-avatar']",
                    "//*[contains(text(), '欢迎回来')]",
                    "//div[contains(@class, 'user-info') and contains(text(), '欢迎')]"
                ]
                
                for indicator in reliable_indicators:
                    try:
                        await self.page.wait_for_selector(indicator, timeout=3000)
                        self.log(f"✅ 通过辅助指标{indicator}确认登录成功")
                        return True
                    except:
                        continue
            
            # 步骤4：检查URL是否为后台首页（最后一道防线，但不是唯一依据）
            backend_url = self.config.get("backend_url", "https://oz.wayrine.cn/Index/index.html")
            if backend_url in current_url:
                self.log(f"⚠️ URL是后台页但未检测到登录元素，可能是会话过期，URL={current_url}")
                return False
            
            self.log(f"❌ 未检测到登录状态，当前URL={current_url}")
            return False
        except Exception as e:
            self.log(f"检查登录状态时出错: {str(e)}")
            return False

    async def login_backend(self):
        """强化的登录状态验证流程，确保Cookie正确注入并真正生效 - 移除API认证残留逻辑"""
        try:
            # 1. 确保浏览器已初始化
            if not self.page:
                self.log("浏览器未初始化，主动初始化浏览器用于验证Cookie有效性...")
                # 检查是否有外部传入的用户数据目录
                user_data_dir = self.config.get('user_data_dir')
                if not await self.init_browser(user_data_dir):
                    self.log("浏览器初始化失败")
                    return False
            
            # 2. 强制优先检查并应用外部共享Cookie（唯一认证方式）
            # 使用标准化的'cookies'键名，与get_shared_cookies方法保持一致
            shared_cookies = self.config.get('cookies')
            if shared_cookies and isinstance(shared_cookies, list) and len(shared_cookies) > 0:
                self.log(f"✅ 检测到外部共享Cookie（{len(shared_cookies)}个），准备应用")
                try:
                    # 准备URL信息
                    backend_url = self.config.get("backend_url", "https://oz.wayrine.cn/Index/index.html")
                    
                    # 转换并过滤有效的Cookie
                    valid_cookies = []
                    for cookie in shared_cookies:
                        # 确保Cookie包含必要字段
                        if not all(k in cookie for k in ["name", "value", "domain", "path"]):
                            missing_fields = [k for k in ["name", "value", "domain", "path"] if k not in cookie]
                            self.log(f"⚠️ 过滤无效Cookie: {cookie.get('name', 'unknown')}，缺失字段: {missing_fields}")
                            continue
                        
                        # 补全Cookie的URL字段（关键，确保Cookie正确关联到域名）
                        cookie_with_url = cookie.copy()
                        if "url" not in cookie_with_url:
                            domain = cookie_with_url["domain"].lstrip('.')
                            cookie_with_url["url"] = f"https://{domain}"
                        valid_cookies.append(cookie_with_url)
                    
                    self.log(f"已过滤出{len(valid_cookies)}条有效Cookie")
                    if not valid_cookies:
                        self.log("⚠️ 没有有效的Cookie可应用")
                    else:
                        # 清除现有的cookies，避免冲突
                        self.log("清除现有cookies，准备应用共享Cookie...")
                        await self.page.context.clear_cookies()
                        
                        # 应用有效Cookie - 关键步骤
                        self.log(f"正在应用有效共享Cookie（共{len(valid_cookies)}个）...")
                        await self.page.context.add_cookies(valid_cookies)
                        
                        # 验证Cookie是否成功注入
                        injected_cookies = await self.page.context.cookies()
                        self.log(f"✅ 向浏览器注入Cookie完成：共{len(injected_cookies)}条")
                        
                        # 先访问后台首页，而不是登录页
                        self.log(f"导航到后台首页: {backend_url}")
                        await self.page.goto(backend_url, wait_until="networkidle")  # 等待网络空闲，确保页面完全加载
                        await self.page.wait_for_timeout(3000)  # 额外等待，确保JS执行完成
                        
                        # 验证Cookie有效性
                        if await self.check_login_status():
                            self.log("✅ Cookie注入成功，登录状态验证通过")
                            return True
                        else:
                            self.log("⚠️ 应用Cookie后登录状态验证失败")
                            # 尝试刷新页面再次验证
                            self.log("尝试刷新页面再次验证...")
                            await self.page.reload(wait_until="networkidle")
                            await self.page.wait_for_timeout(3000)
                            if await self.check_login_status():
                                self.log("✅ 刷新页面后登录状态验证通过")
                                return True
                except Exception as e:
                    self.log(f"应用共享Cookie时出错: {str(e)}")
                    import traceback
                    self.log(traceback.format_exc())
            else:
                self.log("未检测到有效的外部共享Cookie")
            
            # 3. 检查是否有共享的用户数据目录
            if self.config.get('user_data_dir'):
                self.log("尝试使用用户数据目录中的会话信息")
                backend_url = self.config.get("backend_url", "https://oz.wayrine.cn/Index/index.html")
                await self.page.goto(backend_url, wait_until="networkidle")
                await self.page.wait_for_timeout(3000)
                if await self.check_login_status():
                    self.log("✅ 通过用户数据目录恢复登录状态")
                    return True
            
            # 4. 最终检查当前页面的登录状态
            current_status = await self.check_login_status()
            if current_status:
                self.log("✅ 当前页面登录状态验证通过")
            else:
                self.log("❌ 当前页面登录状态验证失败")
            
            # 5. 如果所有验证都失败，返回False，让调用者决定下一步
            return current_status
        except Exception as e:
            self.log(f"登录验证过程中出错: {str(e)}")
            import traceback
            self.log(traceback.format_exc())
            return False

    async def manual_login(self):
        """手动登录等待"""
        self.log("进入手动登录模式，请在浏览器中完成登录...")
        self.log(f"等待登录时间: {self.config['manual_login_timeout']}秒")
        
        # 等待登录成功或超时
        login_success = False
        start_time = time.time()
        
        while not login_success and time.time() - start_time < self.config['manual_login_timeout']:
            try:
                # 检查是否存在登录成功的元素
                await self.page.wait_for_selector(
                    self.config['xpaths']['login_success_indicator'], 
                    state="visible", 
                    timeout=1000
                )
                login_success = True
                self.log("检测到登录成功")
                break
            except:
                # 未检测到登录成功，继续等待
                remaining = int(self.config['manual_login_timeout'] - (time.time() - start_time))
                if remaining % 10 == 0:  # 每10秒显示一次倒计时
                    self.log(f"等待登录中... 剩余时间: {remaining}秒")
                await self.page.wait_for_timeout(1000)
        
        return login_success

    def read_skus_from_file(self, file_path):
        """从文件中读取SKU列表"""
        skus = []
        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    # 移除行首尾空白字符
                    sku = line.strip()
                    # 忽略空行和以#开头的注释行
                    if sku and not sku.startswith('#'):
                        skus.append(sku)
            self.log(f"从文件 {os.path.basename(file_path)} 读取到 {len(skus)} 个SKU")
        except Exception as e:
            self.log(f"读取文件 {file_path} 失败: {str(e)}")
        return skus

    def merge_supplement_files(self):
        """合并补充文件到库存文件"""
        try:
            # 获取配置的文件夹路径
            supplement_folder = self.config.get('supplement_folder')
            stock_folder = self.config.get('stock_folder')
            processed_folder = self.config.get('processed_folder')
            
            # 确保必要的文件夹存在
            if not all([supplement_folder, stock_folder, processed_folder]):
                self.log("合并补充文件失败：文件夹配置不完整")
                return False
            
            os.makedirs(processed_folder, exist_ok=True)
            
            self.log(f"开始合并补充文件，补充文件夹: {supplement_folder}")
            
            # 获取所有补充文件
            supplement_files = []
            for root, _, files in os.walk(supplement_folder):
                for file in files:
                    if file.endswith('.txt') and not file.startswith('~$'):
                        supplement_files.append(os.path.join(root, file))
            
            if not supplement_files:
                self.log("未找到任何补充文件")
                return True
            
            self.log(f"找到 {len(supplement_files)} 个补充文件")
            
            # 处理每个补充文件
            for supplement_file in supplement_files:
                file_name = os.path.basename(supplement_file)
                target_stock_file = os.path.join(stock_folder, file_name)
                
                # 读取补充文件的SKU
                supplement_skus = self.read_skus_from_file(supplement_file)
                if not supplement_skus:
                    self.log(f"跳过空的补充文件: {file_name}")
                    # 即使文件为空，也移动到已处理文件夹
                    dest_path = os.path.join(processed_folder, file_name)
                    # 如果目标文件已存在，添加时间戳
                    if os.path.exists(dest_path):
                        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
                        name, ext = os.path.splitext(file_name)
                        dest_path = os.path.join(processed_folder, f"{name}_{timestamp}{ext}")
                    shutil.move(supplement_file, dest_path)
                    continue
                
                # 读取目标库存文件的SKU（如果存在）
                stock_skus = []
                if os.path.exists(target_stock_file):
                    stock_skus = self.read_skus_from_file(target_stock_file)
                
                # 合并SKU并去重
                merged_skus = list(set(stock_skus + supplement_skus))
                
                # 写入合并后的SKU到库存文件
                with open(target_stock_file, 'w', encoding='utf-8') as f:
                    for sku in merged_skus:
                        f.write(sku + '\n')
                
                self.log(f"已合并 {len(supplement_skus)} 个SKU到 {file_name}，合并后共 {len(merged_skus)} 个SKU")
                
                # 移动补充文件到已处理文件夹
                dest_path = os.path.join(processed_folder, file_name)
                # 如果目标文件已存在，添加时间戳
                if os.path.exists(dest_path):
                    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
                    name, ext = os.path.splitext(file_name)
                    dest_path = os.path.join(processed_folder, f"{name}_{timestamp}{ext}")
                shutil.move(supplement_file, dest_path)
            
            self.log("所有补充文件合并完成")
            return True
        except Exception as e:
            self.log(f"合并补充文件过程中发生错误: {str(e)}")
            return False

    async def switch_to_iframe(self, iframe_xpath, switch_to_default_first=True):
        """切换到指定的iframe"""
        try:
            # 如果需要先切回默认上下文
            if switch_to_default_first:
                try:
                    await self.page.frame_locator(iframe_xpath).first.frame_locator('body')
                    # 如果上面的尝试没有抛出异常，说明可能已经在这个iframe中
                except:
                    await self.page.wait_for_timeout(1000)
            
            # 尝试找到iframe元素
            iframe = None
            retry_count = 0
            max_retries = 3
            
            while retry_count < max_retries and not iframe:
                try:
                    # 首先尝试直接查找iframe元素
                    iframe_element = await self.page.wait_for_selector(iframe_xpath, state="visible", timeout=2000)
                    if iframe_element:
                        # 尝试使用frame_locator获取iframe
                        iframe = self.page.frame_locator(iframe_xpath).first
                        break
                except Exception as e:
                    retry_count += 1
                    self.log(f"尝试 {retry_count} 切换到iframe {iframe_xpath} 失败: {str(e)}")
                    await self.page.wait_for_timeout(1000)
            
            if not iframe:
                # 尝试另一种方式：直接通过元素获取contentFrame
                try:
                    iframe_element = await self.page.wait_for_selector(iframe_xpath, state="visible", timeout=2000)
                    if iframe_element:
                        iframe = await iframe_element.content_frame()
                except:
                    pass
            
            if iframe:
                self.log(f"成功切换到iframe: {iframe_xpath}")
                return iframe
            else:
                self.log(f"无法切换到iframe: {iframe_xpath}")
                return None
        except Exception as e:
            self.log(f"切换iframe时发生错误: {str(e)}")
            return None

    def group_files_by_license(self):
        """按LICENSE分组文件"""
        stock_folder = self.config.get('stock_folder')
        if not stock_folder or not os.path.exists(stock_folder):
            self.log(f"库存文件夹不存在: {stock_folder}")
            return {}
        
        self.log(f"开始按LICENSE分组，库存文件夹: {stock_folder}")
        
        # 获取所有库存txt文件（排除已上传记录）
        stock_files = []
        for root, _, files in os.walk(stock_folder):
            for file in files:
                if file.endswith(".txt") and not (file.startswith("~$") or "已上传" in file):
                    stock_files.append(os.path.join(root, file))
        
        if not stock_files:
            self.log("未找到任何库存txt文件（排除已上传记录）")
            return {}
        
        # 按文件夹名分组（LICENSE组文件夹）
        license_groups = {}
        for file_path in stock_files:
            license_group = os.path.basename(os.path.dirname(file_path))
            if license_group not in license_groups:
                license_groups[license_group] = []
            license_groups[license_group].append(file_path)
        
        # 自然排序函数
        def natural_sort_key(name):
            parts = re.split(r'(\d+)', name)
            return [int(part) if part.isdigit() else part.lower() for part in parts]
        
        # 排序并返回结果
        sorted_group_names = sorted(license_groups.keys(), key=natural_sort_key)
        sorted_groups = {group: license_groups[group] for group in sorted_group_names}
        
        self.log(f"按LICENSE分组完成: {len(sorted_groups)}个组，{sum(len(files) for files in sorted_groups.values())}个文件")
        return sorted_groups

    def read_shop_quota(self):
        """读取店铺限额文件"""
        quota_file = os.path.join(self.config.get('stock_folder', ''), '店铺限额.txt')
        shop_quota = {}
        
        if not os.path.exists(quota_file):
            self.log(f"店铺限额文件不存在: {quota_file}")
            return shop_quota
        
        try:
            with open(quota_file, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    
                    # 尝试匹配店铺名和限额数字
                    match = re.match(r'(.*?)\s*(\d+)', line)
                    if match:
                        shop_name = match.group(1).strip()
                        quota = int(match.group(2))
                        shop_quota[shop_name] = quota
            
            self.log(f"成功读取店铺限额文件，共{len(shop_quota)}个店铺限额记录")
        except Exception as e:
            self.log(f"读取店铺限额文件失败: {str(e)}")
        
        return shop_quota

    def update_shop_quota(self, shop_name, used_quota):
        """更新店铺限额文件"""
        quota_file = os.path.join(self.config.get('stock_folder', ''), '店铺限额.txt')
        
        if not os.path.exists(quota_file):
            self.log(f"店铺限额文件不存在: {quota_file}")
            return False
        
        try:
            # 读取当前限额
            shop_quota = self.read_shop_quota()
            
            # 更新限额（减去已使用的数量）
            # 查找匹配的店铺名（支持模糊匹配）
            updated = False
            for key in list(shop_quota.keys()):
                if shop_name in key:
                    shop_quota[key] = max(0, shop_quota[key] - used_quota)
                    updated = True
                    self.log(f"更新店铺 '{key}' 限额: 减少 {used_quota} 个，剩余 {shop_quota[key]} 个")
                    break
            
            if not updated:
                self.log(f"未找到匹配的店铺名 '{shop_name}'")
                return False
            
            # 写回文件
            with open(quota_file, 'w', encoding='utf-8') as f:
                for shop, quota in shop_quota.items():
                    f.write(f"{shop} {quota}\n")
            
            self.log("店铺限额文件更新成功")
            return True
        except Exception as e:
            self.log(f"更新店铺限额文件失败: {str(e)}")
            return False

    def get_uploaded_skus(self, license_group):
        """获取已上传的SKU列表"""
        uploaded_sku_folder = self.config.get('uploaded_sku_folder', '已上传SKU')
        uploaded_file = os.path.join(uploaded_sku_folder, f"{license_group}_已上传.txt")
        
        uploaded_skus = []
        
        # 如果文件存在，读取已上传的SKU
        if os.path.exists(uploaded_file):
            try:
                with open(uploaded_file, 'r', encoding='utf-8') as f:
                    for line in f:
                        sku = line.strip()
                        if sku:
                            uploaded_skus.append(sku)
                # 去重
                uploaded_skus = list(set(uploaded_skus))
                self.log(f"读取到 {license_group} 已上传的SKU数量: {len(uploaded_skus)}")
            except Exception as e:
                self.log(f"读取已上传SKU文件失败: {str(e)}")
        
        return uploaded_skus, uploaded_file

    def save_uploaded_skus(self, uploaded_file, skus):
        """保存已上传的SKU到文件"""
        try:
            # 确保已上传SKU文件夹存在
            os.makedirs(os.path.dirname(uploaded_file), exist_ok=True)
            
            # 读取已有的上传记录（如果有）
            existing_skus = []
            if os.path.exists(uploaded_file):
                with open(uploaded_file, 'r', encoding='utf-8') as f:
                    existing_skus = [line.strip() for line in f if line.strip()]
            
            # 合并新的SKU并去重
            all_skus = list(set(existing_skus + skus))
            
            # 写入文件
            with open(uploaded_file, 'w', encoding='utf-8') as f:
                for sku in all_skus:
                    f.write(sku + '\n')
            
            self.log(f"已保存 {len(skus)} 个新上传的SKU到 {os.path.basename(uploaded_file)}")
            return True
        except Exception as e:
            self.log(f"保存已上传SKU文件失败: {str(e)}")
            # 重试一次
            try:
                time.sleep(1)
                with open(uploaded_file, 'w', encoding='utf-8') as f:
                    for sku in skus:
                        f.write(sku + '\n')
                self.log(f"重试成功，已保存 {len(skus)} 个新上传的SKU")
                return True
            except Exception as e2:
                self.log(f"重试保存失败: {str(e2)}")
                return False

    def remove_uploaded_skus_from_source(self, source_file, uploaded_skus):
        """从源文件中移除已上传的SKU"""
        try:
            # 读取源文件所有SKU
            all_skus = []
            with open(source_file, 'r', encoding='utf-8') as f:
                all_skus = [line.strip() for line in f if line.strip()]
            
            # 过滤掉已上传的SKU
            remaining_skus = [sku for sku in all_skus if sku not in uploaded_skus]
            
            # 如果有剩余SKU，写回源文件；否则删除源文件
            if remaining_skus:
                with open(source_file, 'w', encoding='utf-8') as f:
                    for sku in remaining_skus:
                        f.write(sku + '\n')
                self.log(f"从 {os.path.basename(source_file)} 移除了 {len(uploaded_skus)} 个已上传SKU，剩余 {len(remaining_skus)} 个SKU")
            else:
                os.remove(source_file)
                self.log(f"{os.path.basename(source_file)} 中的所有SKU已上传完成，删除该文件")
        except Exception as e:
            self.log(f"从源文件移除已上传SKU失败: {str(e)}")

    async def get_table_state(self):
        """获取表格当前状态"""
        try:
            table_state = {
                'row_count': 0,
                'last_row': {}
            }
            
            # 尝试多种XPath定位表格
            table_xpaths = [
                self.config['xpaths']['table_xpath'],
                "//table",
                "//*[@class='table']"
            ]
            
            table_found = False
            for table_xpath in table_xpaths:
                try:
                    # 等待表格元素可见
                    await self.page.wait_for_selector(table_xpath, state="visible", timeout=1000)
                    
                    # 获取所有行
                    rows = await self.page.query_selector_all(f"{table_xpath}//tbody/tr")
                    if rows:
                        table_state['row_count'] = len(rows)
                        
                        # 获取最后一行的信息
                        last_row = rows[-1]
                        cells = await last_row.query_selector_all("td")
                        
                        if cells:
                            # 假设第一列是店铺ID，第二列是商品编号，最后一列可能包含添加时间
                            table_state['last_row'] = {
                                'store_id': await cells[0].inner_text() if len(cells) > 0 else '',
                                'product_number': await cells[1].inner_text() if len(cells) > 1 else '',
                                'add_time': await cells[-1].inner_text() if len(cells) > 0 else ''
                            }
                        
                        table_found = True
                        self.log(f"成功获取表格状态: {len(rows)} 行数据")
                        break
                except:
                    continue
            
            if not table_found:
                self.log("无法定位表格元素")
            
            return table_state
        except Exception as e:
            self.log(f"获取表格状态时发生错误: {str(e)}")
            return {'row_count': 0, 'last_row': {}}

    async def safe_click(self, selector, retries=3, delay=1000):
        """安全点击元素，支持重试"""
        for attempt in range(retries):
            try:
                element = await self.page.wait_for_selector(selector, state="visible", timeout=2000)
                if element:
                    # 确保元素可交互
                    is_enabled = await element.is_enabled()
                    is_visible = await element.is_visible()
                    
                    if is_enabled and is_visible:
                        await element.click()
                        self.log(f"成功点击元素: {selector} (尝试 {attempt+1})")
                        return True
                    else:
                        self.log(f"元素 {selector} 不可交互 (尝试 {attempt+1})")
            except Exception as e:
                self.log(f"点击元素 {selector} 失败: {str(e)} (尝试 {attempt+1})")
            
            # 等待后重试
            if attempt < retries - 1:
                await self.page.wait_for_timeout(delay)
        
        self.log(f"所有尝试均失败，无法点击元素: {selector}")
        return False

    async def detect_success_via_script(self, expected_store_id=None, initial_table_state=None):
        """通过脚本检测上传成功状态"""
        if not initial_table_state:
            # 如果没有提供初始状态，获取当前状态作为初始状态
            initial_table_state = await self.get_table_state()
            await self.page.wait_for_timeout(2000)  # 等待可能的变化
        
        self.log("开始检测上传结果...")
        
        # 设置检测参数
        wait_time = 60  # 等待60秒
        check_interval = 1  # 每1秒检查一次
        start_time = time.time()
        consecutive_no_change = 0
        last_page_state = (initial_table_state['row_count'], initial_table_state['last_row'].get('add_time', ''))
        
        try:
            while time.time() - start_time < wait_time:
                # 获取当前表格状态
                current_table_state = await self.get_table_state()
                
                # 条件1: 行数增加（新行被添加）
                if current_table_state['row_count'] > initial_table_state['row_count']:
                    self.log(f"检测到表格行数变化: {initial_table_state['row_count']} → {current_table_state['row_count']}")
                    
                    # 获取新添加的行
                    new_row = current_table_state['last_row']
                    
                    # 检查新行是否符合条件
                    # 条件a: 时间是否为当前时间附近
                    time_match = False
                    if new_row.get('add_time'):
                        # 尝试从时间字符串中提取时间信息
                        try:
                            # 支持多种时间格式
                            time_formats = ['%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%H:%M:%S', '%H:%M']
                            row_time = None
                            
                            for fmt in time_formats:
                                try:
                                    row_time = datetime.strptime(new_row['add_time'], fmt)
                                    break
                                except ValueError:
                                    continue
                            
                            # 如果解析成功，检查是否在当前时间的1分钟内
                            if row_time:
                                # 如果时间没有年份，添加当前年份
                                if row_time.year == 1900:  # strptime默认年份
                                    row_time = row_time.replace(year=datetime.now().year)
                                
                                time_diff = (datetime.now() - row_time).total_seconds()
                                time_match = abs(time_diff) < 60  # 1分钟内
                                if time_match:
                                    self.log(f"✅ 新行时间符合当前时间范围: {new_row['add_time']}")
                        except:
                            # 无法解析时间，跳过时间检查
                            pass
                    
                    # 检查店铺ID
                    store_id_match = False
                    if expected_store_id and new_row['store_id']:
                        if new_row['store_id'] == expected_store_id or expected_store_id in new_row['store_id']:
                            store_id_match = True
                            self.log(f"✅ 新行店铺ID匹配: {new_row['store_id']}")
                    
                    # 检查编号
                    product_match = bool(new_row['product_number'])
                    if product_match:
                        self.log(f"✅ 新行包含有效编号: {new_row['product_number']}")
                    
                    if time_match or store_id_match or product_match:
                        self.log("✅ 新行符合上传成功条件")
                        return True
                
                # 条件2: 行数未变但最后一行数据更新（可能替换了失败记录）
                elif current_table_state['row_count'] == initial_table_state['row_count'] and initial_table_state['row_count'] > 0:
                    initial_last_add_time = initial_table_state['last_row'].get('add_time', '')
                    current_last_add_time = current_table_state['last_row'].get('add_time', '')
                    
                    if initial_last_add_time != current_last_add_time:
                        self.log(f"⚠️ 表格行数未变但最后行时间变化: {initial_last_add_time} → {current_last_add_time}")
                        # 检查更新行是否符合条件（同上述逻辑）
                        updated_row = current_table_state['last_row']
                        # 如果符合条件则返回True
                
                # 检查全局成功提示
                try:
                    global_success_elements = await self.page.locator(
                        "//*[contains(text(),'上传成功') or contains(text(),'处理成功')]").all()
                    if global_success_elements:
                        for element in global_success_elements:
                            if await element.is_visible():
                                text = await element.inner_text()
                                self.log(f"✅ 找到全局成功提示: {text}")
                                return True
                except:
                    pass
                
                # 检测翻页元素并尝试翻页
                current_page_state = (current_table_state['row_count'], current_table_state['last_row'].get('add_time', ''))
                
                # 检查页面是否有变化
                if current_page_state == last_page_state:
                    consecutive_no_change += 1
                else:
                    consecutive_no_change = 0
                    last_page_state = current_page_state
                
                if consecutive_no_change >= 1:
                    self.log("尝试定位翻页元素并检查是否需要翻页...")
                    next_page_clicked = False
                    
                    # 尝试所有可能的翻页XPath
                    pagination_xpaths = [
                        "//*[@id='dataTable_paginate']/ul/li[last()]/a",
                        "//*[contains(@class, 'pagination')]//li[last()]/a",
                        "//a[contains(text(),'下一页') or contains(@class, 'next')]"
                    ]
                    for pag_xpath in pagination_xpaths:
                        try:
                            next_page_button = await self.page.wait_for_selector(pag_xpath, state="visible", timeout=1000)
                            # 检查按钮是否可点击（不是禁用状态）
                            if next_page_button:
                                is_enabled = await next_page_button.is_enabled()
                                is_visible = await next_page_button.is_visible()
                                button_classes = await next_page_button.get_attribute('class') or ''
                                
                                if is_enabled and is_visible and 'disabled' not in button_classes and 'disable' not in button_classes:
                                    self.log(f"✅ 找到可用的翻页按钮，尝试点击...")
                                    await next_page_button.click()
                                    await self.page.wait_for_timeout(2000)  # 等待页面加载
                                    next_page_clicked = True
                                    consecutive_no_change = 0  # 重置连续无变化计数
                                    break
                                else:
                                    self.log(f"按钮存在但不可用: {pag_xpath}")
                        except Exception as e:
                            # 忽略单个XPath查找失败
                            continue
                    
                    if not next_page_clicked:
                        self.log("ℹ️ 未找到可用的翻页按钮或已到达最后一页")
                
                # 继续等待
                await self.page.wait_for_timeout(check_interval * 1000)
                elapsed = int(time.time() - start_time)
                remaining = wait_time - elapsed
                self.log(f"继续等待... 已等待{elapsed}秒，剩余{remaining}秒")
                
            # 超时处理
            self.log(f"❌ 超时未检测到表格变化（等待{wait_time}秒）")
            return False
        except Exception as e:
            self.log(f"检测过程异常: {str(e)}")
            return False

    async def upload_products(self):
        """核心上传逻辑（使用优化的成功检测方法） - 移除API认证相关逻辑"""
        if self.is_running:
            self.log("上一个任务尚未完成，跳过本次上传")
            return
            
        self.is_running = True
        try:
            # 检查是否在上传时段
            current_hour = datetime.now().hour
            start_hour, end_hour = self.config["upload_hours"]
            if not (start_hour <= current_hour < end_hour):
                self.log(f"当前时间 {current_hour}:00 不在上传时段（{start_hour}:00-{end_hour}:00），跳过")
                return

            self.log("="*80)
            self.log("开始执行批量上传任务（使用Cookie认证）")
            self.log("="*80)

            # 确保浏览器可用
            if not self.page:
                self.log("浏览器未初始化，尝试启动...")
                if not await self.init_browser():
                    self.log("❌ 浏览器启动失败，终止上传")
                    return

            # 确保登录状态
            if not await self.login_backend():
                self.log("❌ 登录失败，终止上传")
                return

            # 获取按顺序分组的库存文件
            license_groups = self.group_files_by_license()
            if not license_groups:
                self.log("❌ 未找到任何执照组，终止上传")
                return

            # 上传统计
            total_uploaded = 0
            upload_limit = self.config["products_per_hour"]

            # 遍历每个执照组上传
            for license_group, file_paths in license_groups.items():
                self.log(f"\n" + "="*60)
                self.log(f"📌 开始处理执照组: {license_group}")
                self.log(f"📁 该组包含 {len(file_paths)} 个文件")
                self.log("="*60)

                # 处理组内每个文件
                for file_idx, stock_path in enumerate(file_paths, 1):
                    # 使用店铺级上传限制
                    batch_size = self.products_per_shop_per_hour

                    # 读取当前文件的SKU
                    file_name = os.path.basename(stock_path)
                    self.log(f"\n📄 处理文件 {file_idx}/{len(file_paths)}: {file_name}（计划上传{batch_size}个）")
                    all_skus = self.read_skus_from_file(stock_path)
                    if not all_skus:
                        self.log(f"⚠️ 文件'{file_name}'无有效SKU，跳过")
                        continue

                    # 选取前N个SKU（未上传过的）
                    uploaded_skus, uploaded_file = self.get_uploaded_skus(license_group)
                    to_upload_skus = [sku for sku in all_skus if sku not in uploaded_skus][:batch_size]
                    if not to_upload_skus:
                        self.log(f"⚠️ 文件'{file_name}'无新SKU可上传（已上传{len(uploaded_skus)}个），跳过")
                        continue
                    self.log(f"🔍 待上传SKU列表: {to_upload_skus}")

                    # 核心上传步骤
                    upload_success = False
                    selected_shop_id = None
                    try:
                        # 1. 进入上传页面（点击两次上传按钮）
                        await self.page.bring_to_front()
                        if not await self.safe_click(self.config["xpaths"]["upload_button_first"]):
                            raise Exception("无法点击第一个上传按钮")
                        await self.page.wait_for_timeout(2000)
                        if not await self.safe_click(self.config["xpaths"]["upload_button_second"]):
                            raise Exception("无法点击第二个上传按钮")
                        await self.page.wait_for_timeout(3000)  # 等待页面加载

                        # 2. 切换到外层iframe
                        outer_iframe = await self.switch_to_iframe(self.config["xpaths"]["target_iframe"])
                        if not outer_iframe:
                            raise Exception("无法切换到外层iframe")

                        # 3. 点击添加按钮
                        if not await self.safe_click(self.config["xpaths"]["add_button"]):
                            raise Exception("无法点击添加按钮")
                        await self.page.wait_for_timeout(self.config["popup_load_delay"] * 1000)

                        # 4. 切换到内层iframe（弹窗）
                        inner_iframe = await self.switch_to_iframe(
                            self.config["xpaths"]["inner_iframe_xpath"],
                            switch_to_default_first=False
                        )
                        if not inner_iframe:
                            raise Exception("无法切换到内层弹窗iframe")

                        # 5. 选择店铺并记录店铺ID
                        try:
                            # 初始化店铺上传统计
                            self.products_per_shop_per_hour = self.config.get('products_per_shop_per_hour', 5)
                            self.shop_upload_counts = defaultdict(int)
                            
                            # 读取店铺限额信息
                            shop_quota = self.read_shop_quota()
                                
                            shop_select = await self.page.wait_for_selector(self.config["xpaths"]["shop_select"], state="visible", timeout=15000)
                            
                            # 获取所有选项
                            options = await shop_select.query_selector_all("option")
                            shop_keyword = os.path.splitext(file_name)[0]
                            # 精确匹配执照部分（分割'-'前的文本）
                            license_name = shop_keyword.split('-')[0] if '-' in shop_keyword else shop_keyword
                            self.log(f"🔍 正在查找执照组 '{license_name}' 下的所有店铺...")
                            
                            # 收集所有匹配的店铺 - 修改匹配规则为包含执照组关键词
                            matched_shops = []
                            for option in options:
                                option_text = await option.inner_text()
                                option_value = await option.get_attribute("value") or option_text
                                # 匹配规则：选项文本包含执照组关键词（如"五本"）
                                if license_name in option_text:
                                    matched_shops.append({
                                        'text': option_text.strip(),
                                        'value': option_value.strip()
                                    })
                            
                            if not matched_shops:
                                # 未匹配到则选择第一个店铺
                                if options:
                                    first_option = options[0]
                                    selected_shop_text = await first_option.inner_text()
                                    selected_shop_value = await first_option.get_attribute("value") or selected_shop_text
                                    selected_shop = {
                                        'text': selected_shop_text.strip(),
                                        'value': selected_shop_value.strip()
                                    }
                                    matched_shops = [selected_shop]
                                    self.log(f"⚠️ 未找到匹配店铺，选择默认第一个: {selected_shop['text']} (ID: {selected_shop['value']})")
                            else:
                                self.log(f"✅ 找到 {len(matched_shops)} 家匹配店铺")
                            
                            # 为每个店铺分配独立的已上传记录文件
                            # 保存当前执照组的原始SKU列表，用于所有店铺
                            # 遍历所有匹配店铺上传
                            for shop in matched_shops:
                                # 实时读取源文件获取最新SKU列表
                                all_skus = self.read_skus_from_file(stock_path)
                                original_all_skus = all_skus.copy()
                                shop_id = shop['value']
                                shop_name = shop['text']

                                # 检查店铺每小时上传限制
                                if shop_id not in self.shop_upload_counts:
                                    self.shop_upload_counts[shop_id] = 0
                                remaining_quota = self.products_per_shop_per_hour - self.shop_upload_counts[shop_id]
                                if remaining_quota <= 0:
                                    self.log(f"⚠️ 店铺 {shop_name} 已达每小时上传上限({self.products_per_shop_per_hour}个)，跳过")
                                    continue
                                
                                # 检查店铺限额文件中的剩余可上传数量
                                shop_quota = self.read_shop_quota()
                                self.log(f"📊 成功读取店铺限额文件，共加载 {len(shop_quota)} 个店铺限额记录")
                                # 模糊匹配店铺名（按名称长度倒序，确保最长匹配优先）
                                matching_shop = None
                                # 按店铺名长度倒序排序，避免短名称优先匹配
                                sorted_quota_shops = sorted(shop_quota.keys(), key=lambda x: len(x), reverse=True)
                                for quota_shop in sorted_quota_shops:
                                    if quota_shop in shop_name:
                                        matching_shop = quota_shop
                                        break
                                if matching_shop:
                                    shop_remaining_quota = shop_quota[matching_shop]
                                    self.log(f"🎯 店铺 '{shop_name}' 匹配限额记录 '{matching_shop}'，剩余可上传数量: {shop_remaining_quota}")
                                    if shop_remaining_quota <= 0:
                                        self.log(f"❌ 店铺 '{shop_name}' 剩余可上传数量为 0，跳过上传")
                                        continue
                                    self.log(f"✅ 店铺 '{shop_name}' 剩余可上传数量: {shop_remaining_quota}")
                                else:
                                    self.log(f"⚠️ 未在限额文件中找到店铺 {shop_name} 的记录，仍继续上传")
                                
                                # 为当前店铺分配8个不重复的SKU
                                # 读取当前店铺的已上传记录（使用店铺名作为标识）
                                shop_specific_uploaded_file = os.path.join(
                                    self.config["uploaded_sku_folder"], 
                                    f"{license_name}_{shop_name.replace('/', '_')}_已上传.txt"
                                )
                                
                                # 获取该店铺已上传的SKU
                                shop_uploaded_skus = []
                                if os.path.exists(shop_specific_uploaded_file):
                                    try:
                                        with open(shop_specific_uploaded_file, "r", encoding="utf-8", errors="ignore") as f:
                                            shop_uploaded_skus = [line.strip() for line in f if line.strip()]
                                    except Exception as e:
                                        self.log(f"读取店铺{shop_name}已上传SKU失败: {str(e)}")
                                
                                # 从原始SKU列表中选择未上传过的SKU，每个店铺8个
                                to_upload_for_shop = [sku for sku in original_all_skus if sku not in shop_uploaded_skus][:self.products_per_shop_per_hour]
                                
                                if not to_upload_for_shop:
                                    self.log(f"⚠️ 店铺{shop_name}无新SKU可上传，跳过")
                                    continue
                                
                                self.log(f"📦 为店铺{shop_name}分配{len(to_upload_for_shop)}个SKU")
                                
                                try:
                                    # 重新获取店铺选择器（防止元素过时）
                                    shop_select = await self.page.wait_for_selector(self.config["xpaths"]["shop_select"], state="visible", timeout=15000)
                                    
                                    # 选择店铺
                                    await shop_select.select_option(label=shop_name)
                                    selected_shop_id = shop_id
                                    self.log(f"✅ 选择店铺: {shop_name} (ID: {selected_shop_id}) - 准备上传{len(to_upload_for_shop)}个SKU")
                                except Exception as e:
                                    self.log(f"⚠️ 切换店铺 {shop_name} 失败: {str(e)}")
                                    continue
                                
                                # 6. 输入SKU（分步骤输入）- 增加重试和错误处理
                                try:
                                    # 增加重试机制
                                    sku_input_success = False
                                    for sku_input_retry in range(self.retry_attempts):
                                        try:
                                            sku_input = await self.page.wait_for_selector(self.config["xpaths"]["product_id"], state="visible", timeout=15000)
                                            # 确保输入框可交互
                                            await self.page.wait_for_selector(self.config["xpaths"]["product_id"], state="enabled", timeout=10000)
                                            await sku_input.fill("")
                                            await self.page.wait_for_timeout(1000)
                                            
                                            # 使用JavaScript设置value属性作为备选
                                            all_skus_text = "\n".join(to_upload_for_shop)
                                            await self.page.evaluate("(element, text) => element.value = text;", sku_input, all_skus_text)
                                            
                                            # 触发输入事件，确保页面能识别输入
                                            await self.page.evaluate("""
                                                (element) => {
                                                    var event = new Event('input', { bubbles: true });
                                                    element.dispatchEvent(event);
                                                    var changeEvent = new Event('change', { bubbles: true });
                                                    element.dispatchEvent(changeEvent);
                                                }
                                            """, sku_input)
                                            
                                            self.log(f"✅ 完成SKU输入（尝试{sku_input_retry+1}）")
                                            sku_input_success = True
                                            break
                                        except Exception as e:
                                            self.log(f"⚠️ SKU输入尝试 {sku_input_retry+1} 失败: {str(e)}")
                                            if sku_input_retry < self.retry_attempts - 1:
                                                await self.page.wait_for_timeout(2000)  # 等待后重试
                                        
                                    if not sku_input_success:
                                        raise Exception("所有SKU输入尝试均失败")
                                except Exception as e:
                                    self.log(f"⚠️ SKU输入失败: {str(e)}")
                                    # 不中断，尝试下一家店铺
                                    continue
                                
                                # 7. 点击提交按钮
                                if not await self.safe_click(self.config["xpaths"]["submit_button_icon"]):
                                    self.log("⚠️ 无法点击提交按钮，尝试下一家店铺")
                                    continue
                                
                                self.log("✅ 提交按钮点击成功，等待上传结果...")
                                
                                # 获取上传前表格状态
                                initial_table_state = await self.get_table_state()
                                
                                # 8. 检测上传结果
                                upload_success = False
                                try:
                                    upload_success = await self.detect_success_via_script(
                                        expected_store_id=selected_shop_id,
                                        initial_table_state=initial_table_state
                                    )
                                except Exception as e:
                                    self.log(f"检测过程异常: {str(e)}")
                                
                                # 9. 处理上传结果
                                if upload_success:
                                    self.log(f"🎉 店铺{shop_name}批量上传成功！已上传 {len(to_upload_for_shop)} 个SKU")
                                    
                                    # 保存已上传记录（使用店铺特定的文件）
                                    if self.save_uploaded_skus(shop_specific_uploaded_file, to_upload_for_shop):
                                        # 从源文件移除已上传SKU
                                        self.remove_uploaded_skus_from_source(stock_path, to_upload_for_shop)
                                        total_uploaded += len(to_upload_for_shop)
                                        self.shop_upload_counts[shop_id] += len(to_upload_for_shop)
                                        
                                        # 更新店铺限额文件
                                        if shop_name in shop_quota:
                                            self.update_shop_quota(shop_name, len(to_upload_for_shop))
                                    else:
                                        self.log("⚠️ 上传成功但保存记录失败，可能导致重复上传")
                                    
                                    # 上传成功后弹窗消失，立即点击添加按钮开始下一次上传
                                    try:
                                        # 确保切换到正确的上下文
                                        await self.page.bring_to_front()
                                        outer_iframe = await self.switch_to_iframe(self.config["xpaths"]["target_iframe"])
                                        # 点击添加按钮
                                        if outer_iframe and await self.safe_click(self.config["xpaths"]["add_button"]):
                                            self.log("✅ 上传成功后自动点击添加按钮，准备下一次上传")
                                        else:
                                            self.log("⚠️ 上传成功后点击添加按钮失败，将在下一个店铺处理时重试")
                                    except Exception as e:
                                        self.log(f"⚠️ 上传成功后点击添加按钮异常: {str(e)}")
                                    
                                    # 为下一个店铺重新进入iframe
                                    try:
                                        inner_iframe = await self.switch_to_iframe(self.config["xpaths"]["inner_iframe_xpath"], switch_to_default_first=False)
                                    except:
                                        pass
                                    
                                    # 移除break语句，确保继续处理下一家店铺
                                else:
                                    self.log("❌ 上传失败或未检测到成功状态")
                                    # 仅失败时关闭弹窗
                                    try:
                                        await self.page.bring_to_front()
                                        outer_iframe = await self.switch_to_iframe(self.config["xpaths"]["target_iframe"])
                                        if outer_iframe and await self.safe_click(self.config["xpaths"]["add_button"]):
                                            self.log("✅ 上传失败后重新点击添加按钮")
                                        # 为下一个店铺重新进入iframe
                                        try:
                                            inner_iframe = await self.switch_to_iframe(self.config["xpaths"]["inner_iframe_xpath"], switch_to_default_first=False)
                                        except:
                                            pass
                                    except Exception as e:
                                        self.log(f"⚠️ 上传失败后处理异常: {str(e)}")

                        except Exception as e:
                            self.log(f"⚠️ 店铺选择失败: {str(e)}")
                            # 不抛出异常，尝试处理下一个文件
                            continue

                    except Exception as e:
                        self.log(f"❌ 上传过程出错: {str(e)}")
                        try:
                            await self.page.bring_to_front()
                        except:
                            pass

            self.log(f"{'-'*80}")
            self.log(f"批量上传任务完成，本批次共上传 {total_uploaded} 个商品")
            self.log("="*80)

        except Exception as e:
            self.log(f"❌ 上传任务整体出错: {str(e)}")
        finally:
            self.is_running = False

    async def refresh_page(self):
        """刷新当前网页（在下次任务开始时执行）"""
        try:
            if self.page:
                self.log("🔄 准备刷新网页，确保页面状态正常...")
                await self.page.reload()
                await self.page.wait_for_timeout(3000)  # 等待页面刷新完成
                self.log("✅ 网页刷新成功")
                return True
            else:
                self.log("⚠️ 浏览器未初始化，无法刷新网页")
                return False
        except Exception as e:
            self.log(f"❌ 刷新网页失败: {str(e)}")
            return False

    def show_countdown(self, next_run_time):
        """显示倒计时到下次执行时间"""
        import time
        from datetime import datetime
        
        self.log("="*60)
        self.log(f"下次执行时间: {next_run_time.strftime('%Y-%m-%d %H:%M:%S')}")
        self.log("倒计时开始...")
        
        while True:
            now = datetime.now()
            remaining = (next_run_time - now).total_seconds()
            if remaining <= 0:
                break
            
            hours, remainder = divmod(int(remaining), 3600)
            minutes, seconds = divmod(remainder, 60)
            countdown_str = f"⏳ 剩余时间: {hours:02d}:{minutes:02d}:{seconds:02d}"
            
            print(f"\r{countdown_str}", end="", flush=True)
            self.log(countdown_str)
            time.sleep(1)
        
        self.log("\n" + "="*60)

    async def close(self):
        """关闭浏览器和Playwright"""
        try:
            # 优先关闭context（如果存在），因为它会自动关闭browser
            if hasattr(self, 'context') and self.context:
                await self.context.close()
            # 关闭page（如果context未关闭它）
            elif self.page:
                await self.page.close()
                # 关闭browser
                if self.browser:
                    await self.browser.close()
            # 停止playwright
            if self.playwright:
                await self.playwright.stop()
            self.log("✅ 已关闭浏览器和Playwright资源")
        except Exception as e:
            self.log(f"❌ 关闭浏览器时出错: {str(e)}")
            
    async def start_upload(self, config=None, user_data_dir=None, cookies=None):
        """开始上传任务，优先使用共享Cookie资源 - 优化Cookie注入流程"""
        try:
            # 更新配置
            if config:
                self.config.update(config)
                # 确保必要的目录存在
                self.ensure_directories()
            
            # 获取共享资源管理器（如果存在）
            module_manager = None
            if hasattr(self, 'main_window') and self.main_window and hasattr(self.main_window, 'module_manager'):
                module_manager = self.main_window.module_manager
            
            # 从共享资源获取Cookie（优先）和传入的Cookie
            shared_cookies = await self.get_shared_cookies(module_manager, cookies)
            
            # 如果提供了用户数据目录，也存入配置
            if user_data_dir:
                self.config['user_data_dir'] = user_data_dir
                self.log(f"使用用户数据目录: {user_data_dir}")
            
            # 主动初始化浏览器
            self.log("主动初始化浏览器实例用于验证Cookie有效性...")
            browser_initialized = await self.init_browser(user_data_dir)
            if not browser_initialized:
                self.log("浏览器初始化失败，上传任务终止")
                self.upload_complete.emit(False, "浏览器初始化失败")
                return False
            
            # 强制向浏览器注入Cookie（无论是否已有Cookie）
            if shared_cookies and len(shared_cookies) > 0:
                self.log(f"开始向浏览器注入{len(shared_cookies)}条Cookie")
                cookie_injection_success = await self.inject_cookies_to_browser(shared_cookies)
                if not cookie_injection_success:
                    self.log("⚠️ Cookie注入失败，尝试手动登录模式")
            
            # 带重试的登录验证
            login_success = await self.verify_login_with_retry(shared_cookies)
            
            # 如果仍然未登录，尝试手动登录模式
            if not login_success:
                self.log("未登录，进入手动登录模式...")
                login_success = await self.manual_login()
                
                if not login_success:
                    self.log("手动登录超时或失败")
                    await self.close()
                    self.upload_complete.emit(False, "登录失败")
                    return False
            
            # 登录成功，执行上传操作
            self.is_running = True
            self.log("✅ 登录成功，准备开始上传")
            
            # 执行实际的上传方法
            try:
                await self.upload_products()
                self.upload_complete.emit(True, "上传成功完成")
                return True
            except Exception as e:
                self.log(f"上传过程中出错: {str(e)}")
                self.upload_complete.emit(False, f"上传过程中出错: {str(e)}")
                return False
        except Exception as e:
            self.log(f"启动上传任务时出错: {str(e)}")
            self.upload_complete.emit(False, f"启动上传任务时出错: {str(e)}")
            return False
        finally:
            self.is_running = False
            
    async def get_shared_cookies(self, module_manager, cookies_param):
        """从共享资源读取登录模块共享的Cookie - 核心修复版
        优先使用传入的cookies_param，确保Cookie键名统一为'cookies'
        强化Cookie格式检查和日志记录，帮助诊断问题
        """
        shared_cookies = []
        
        # 1. 强制优先检查传入的cookies_param (从主界面直接传递的Cookie)
        if cookies_param:
            self.log(f"✅ 上品模块读取到从主界面传入的Cookie：共{len(cookies_param)}条")
            # 记录Cookie的关键信息，避免泄露敏感数据
            for i, cookie in enumerate(cookies_param[:3]):  # 只记录前3条的关键信息
                self.log(f"   Cookie {i+1}: name={cookie.get('name')}, domain={cookie.get('domain')}")
            shared_cookies = cookies_param
        else:
            self.log("⚠️ 未检测到有效的传入Cookie")
        
        # 2. 从模块管理器获取Cookie作为备选 - 强制使用'cookies'键名
        if module_manager:
            try:
                # 强制使用'cookies'键名（与登录模块保持严格一致）
                cookies = module_manager.get_shared_resource("cookies")
                if cookies and isinstance(cookies, list) and len(cookies) > 0:
                    # 验证Cookie格式是否完整
                    valid_cookies = []
                    for cookie in cookies:
                        if isinstance(cookie, dict) and all(k in cookie for k in ['name', 'value', 'domain', 'path']):
                            valid_cookies.append(cookie)
                        else:
                            missing_fields = []
                            if not isinstance(cookie, dict):
                                self.log(f"⚠️ 过滤非字典类型Cookie: {cookie}")
                            else:
                                missing_fields = [k for k in ['name', 'value', 'domain', 'path'] if k not in cookie]
                                self.log(f"⚠️ 过滤无效Cookie: {cookie.get('name', 'unknown')}，缺失字段: {missing_fields}")
                    
                    self.log(f"✅ 上品模块从共享资源读取到有效Cookie（键名=cookies）：共{len(valid_cookies)}条")
                    # 记录从模块管理器获取的Cookie信息
                    for i, cookie in enumerate(valid_cookies[:3]):
                        self.log(f"   模块Cookie {i+1}: name={cookie.get('name')}, domain={cookie.get('domain')}")
                    
                    # 如果传入的Cookie为空，使用模块管理器的Cookie
                    if not shared_cookies:
                        shared_cookies = valid_cookies
                else:
                    self.log("⚠️ 未从共享资源读取到有效的Cookie（键名=cookies）")
                    # 调试：打印模块管理器的所有资源键名
                    if hasattr(module_manager, 'get_all_shared_resources'):
                        all_resources = module_manager.get_all_shared_resources()
                        self.log(f"调试信息：模块管理器所有资源键名: {list(all_resources.keys())}")
                        # 检查是否有其他可能的Cookie键名
                        for key in all_resources.keys():
                            if 'cookie' in key.lower():
                                self.log(f"调试发现：模块管理器中存在键名'{key}'，包含可能的Cookie数据")
            except Exception as e:
                self.log(f"❌ 从模块管理器获取Cookie时出错: {str(e)}")
        else:
            self.log("❌ 未找到模块管理器，无法从共享资源读取Cookie")
        
        # 3. 关键点：无论如何都记录Cookie获取结果，帮助调试
        if not shared_cookies or len(shared_cookies) == 0:
            self.log("❌ 未获取到有效的认证Cookie")
        else:
            self.log(f"✅ 成功获取到{len(shared_cookies)}条有效认证Cookie")
        
        # 4. 将Cookie存入配置，以便login_backend方法使用
        if shared_cookies:
            self.config['cookies'] = shared_cookies
            self.log("✅ Cookie已存入配置（使用统一键名'cookies'），供login_backend方法使用")
        
        return shared_cookies
        
    async def inject_cookies_to_browser(self, shared_cookies):
        """向浏览器注入Cookie - 核心修复版
        强化日志记录和错误处理，确保Cookie正确注入
        调整流程：先访问域名，再注入Cookie，确保Cookie与域名正确关联
        """
        try:
            if not self.page:
                self.log("❌ 浏览器未初始化，无法注入Cookie")
                return False
            
            if not shared_cookies or not isinstance(shared_cookies, list) or len(shared_cookies) == 0:
                self.log("❌ Cookie为空或格式无效，无法注入")
                return False
            
            # 步骤1：获取并访问基础域名，确保Cookie能够正确关联
            backend_url = self.config.get("backend_url", "https://oz.wayrine.cn/Index/index.html")
            parsed_url = urlparse(backend_url)
            base_domain = parsed_url.netloc
            base_url = f"https://{base_domain}"
            
            self.log(f"🔄 准备注入Cookie前，先访问基础域名: {base_url}")
            await self.page.goto(base_url, wait_until="networkidle", timeout=15000)
            await self.page.wait_for_timeout(2000)
            self.log(f"✅ 成功访问基础域名，当前URL: {self.page.url}")
            
            # 步骤2：清除现有cookies，避免冲突
            await self.page.context.clear_cookies()
            self.log("✅ 已清除浏览器现有Cookie")
            
            # 步骤3：转换Cookie格式并注入 - 确保包含所有必要字段
            playwright_cookies = []
            for cookie in shared_cookies:
                if not isinstance(cookie, dict):
                    self.log(f"⚠️ 跳过非字典类型Cookie")
                    continue
                
                # 创建副本，避免修改原始数据
                cookie_copy = cookie.copy()
                
                # 确保Cookie包含必要字段
                required_fields = ["name", "value", "domain", "path"]
                missing_fields = [k for k in required_fields if k not in cookie_copy]
                
                if missing_fields:
                    self.log(f"⚠️ 跳过无效Cookie: {cookie_copy.get('name', 'unknown')}，缺失字段: {missing_fields}")
                    continue
                
                # 补全Cookie的URL字段（关键，确保Cookie正确关联到域名）
                if "url" not in cookie_copy:
                    domain = cookie_copy["domain"].lstrip('.')
                    cookie_copy["url"] = f"https://{domain}"
                
                playwright_cookies.append(cookie_copy)
            
            if not playwright_cookies:
                self.log("❌ 没有有效的Cookie可供注入")
                return False
            
            # 步骤4：注入Cookie
            self.log(f"🚀 开始向浏览器注入{len(playwright_cookies)}条Cookie...")
            await self.page.context.add_cookies(playwright_cookies)
            self.log(f"✅ 成功向浏览器注入{len(playwright_cookies)}条Cookie")
            
            # 步骤5：验证Cookie是否成功注入
            injected_cookies = await self.page.context.cookies()
            self.log(f"✅ 浏览器当前Cookie数量: {len(injected_cookies)}")
            # 记录注入的Cookie关键信息
            for i, cookie in enumerate(injected_cookies[:3]):
                self.log(f"   已注入Cookie {i+1}: name={cookie.get('name')}, domain={cookie.get('domain')}")
            
            # 步骤6：重新加载页面，使Cookie生效
            self.log("🔄 重新加载页面，使Cookie生效...")
            await self.page.reload(wait_until="networkidle", timeout=15000)
            await self.page.wait_for_timeout(3000)
            self.log(f"✅ 页面重新加载完成，当前URL: {self.page.url}")
            
            # 步骤7：验证登录状态
            login_status = await self.check_login_status()
            if login_status:
                self.log("✅ Cookie注入后登录状态验证通过")
            else:
                self.log("⚠️ Cookie注入后登录状态验证失败，可能需要重新登录")
            
            return True
        except Exception as e:
            self.log(f"❌ 向浏览器注入Cookie时出错: {str(e)}")
            import traceback
            self.log(traceback.format_exc())
            return False
            
    async def verify_login_with_retry(self, shared_cookies, max_retry=2):
        """带重试的登录验证 - 优化版
        优先检查Cookie注入结果，改进登录页检测逻辑
        增加详细的日志记录，帮助定位登录失败原因
        """
        retry_count = 0
        login_success = False
        
        while retry_count <= max_retry:
            try:
                # 访问后台地址
                backend_url = self.config.get('backend_url', 'https://oz.wayrine.cn/Index/index.html')
                self.log(f"正在访问后台地址: {backend_url}")
                await self.page.goto(backend_url, wait_until="networkidle", timeout=15000)
                await self.page.wait_for_timeout(3000)
                
                # 检查是否在登录页
                current_url = self.page.url
                self.log(f"当前页面URL: {current_url}")
                
                if "Login/index.html" in current_url or "login" in current_url.lower():
                    retry_count += 1
                    if retry_count > max_retry:
                        self.log("❌ 当前页面登录状态验证失败")
                        # 输出更多调试信息
                        self.log(f"调试信息：登录页URL={current_url}")
                        # 检查是否有Cookie
                        current_cookies = await self.page.context.cookies()
                        self.log(f"调试信息：当前浏览器Cookie数量={len(current_cookies)}")
                        break
                    
                    self.log(f"⚠️ 第{retry_count}次重试：页面仍在登录页，重新注入Cookie")
                    # 重新注入Cookie
                    if shared_cookies and len(shared_cookies) > 0:
                        self.log(f"正在重新注入{len(shared_cookies)}条Cookie...")
                        await self.inject_cookies_to_browser(shared_cookies)
                    else:
                        self.log("⚠️ 没有可用的Cookie进行重新注入")
                    await self.page.wait_for_timeout(2000)
                    continue
                
                # 检查登录后元素
                login_success = await self.check_login_status()
                if login_success:
                    self.log("✅ 登录验证通过，可开始上品")
                    break
                else:
                    retry_count += 1
                    if retry_count > max_retry:
                        self.log("❌ 登录状态验证失败")
                        # 输出更多调试信息
                        self.log(f"调试信息：页面URL={current_url}，但未检测到登录元素")
                        break
                    
                    self.log(f"⚠️ 第{retry_count}次重试：未检测到登录元素，重新刷新页面")
                    await self.page.reload(wait_until="networkidle", timeout=15000)
                    await self.page.wait_for_timeout(2000)
            except Exception as e:
                retry_count += 1
                self.log(f"⚠️ 第{retry_count}次重试：登录验证异常: {str(e)}")
                if retry_count > max_retry:
                    self.log(f"❌ 登录验证失败：{str(e)}")
                    break
                await self.page.wait_for_timeout(2000)
        
        return login_success

from datetime import datetime, timedelta
import asyncio

async def main():
    uploader = ProductUploaderPlaywright()
    # 立即执行一次合并和上传（调试用）
    uploader.merge_supplement_files()
    
    try:
        # 实现循环执行逻辑
        while True:
            # 下次任务开始前刷新网页
            await uploader.refresh_page()
            
            # 立即执行上传
            await uploader.upload_products()
            
            # 计算下次执行时间
            next_run = datetime.now() + timedelta(hours=1)
            next_run_str = next_run.strftime('%Y-%m-%d %H:%M:%S')
            uploader.log(f"\n🔄 所有店铺执行完毕，下次执行时间: {next_run_str}")
            
            # 等待至下次执行时间
            await asyncio.sleep(3600)
    finally:
        # 确保资源正确释放
        await uploader.close()

if __name__ == "__main__":
    asyncio.run(main())