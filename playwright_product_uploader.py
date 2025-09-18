import os
import asyncio
from PyQt5.QtCore import QObject, pyqtSignal
import sys
import time
from datetime import datetime, timedelta
from collections import defaultdict
import re

# 导入必要的Playwright功能
from playwright.async_api import async_playwright

# 导入必要的ProductUploaderPlaywright功能
from 自动上品_Playwright版 import ProductUploaderPlaywright

# 导入改进的浏览器池管理器
from playwright_browser_manager import (
    get_browser_pool_manager,
    get_shared_browser,
    release_shared_browser,
    get_shared_page
)

class PlaywrightProductUploader(QObject):
    """Playwright商品上传器，用于主界面对接自动上品(Playwright版)的功能"""
    # 定义信号以便与主界面通信
    log_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int)
    upload_finished = pyqtSignal()
    browser_closed_signal = pyqtSignal()  # 添加浏览器关闭信号
    
    def __init__(self, playwright_manager=None, main_window=None):
        super().__init__()
        self.playwright_manager = playwright_manager
        self.main_window = main_window  # 添加main_window属性
        self.is_running = False
        self.uploader = None
        self.config = {
            'stock_folder': '',
            'supplement_folder': '',
            'processed_folder': '',
            'batch_size': 8,
            'products_per_hour': 30,
            'retry_count': 5,
            'uploaded_sku_folder': '已上传SKU',
            'log_folder': 'logs',
            'upload_hours': [8, 22],  # 默认上传时段
            'xpaths': {
                # 基础登录元素（保留原配置）
                'login_username': "//input[@name='username' or @id='username']",
                'login_password': "//input[@name='password' or @id='password']",
                'login_verify_code': "//input[@name='verify_code' or @id='verify_code']",
                'login_button': "//button[contains(text(),'登录') or @type='submit']",
                'login_success_indicator': "//*[contains(text(),'欢迎回来') or @id='user_info']",
                # 上传操作元素（保留原配置）
                'upload_button_first': "//*[@id='side-menu']/li[6]/a/span[1]",
                'upload_button_second': "//*[@id='side-menu']/li[6]/ul/li[1]/a/span",
                'target_iframe': "//div[@id='content-main']/iframe[2]",
                'inner_iframe_xpath': "//div[@class='layui-layer-content']/iframe",
                'add_button': "//*[contains(@id,'add')]/i",  # 优化add按钮定位，增加容错
                'shop_select': "//select[@id='appid']",
                'product_id': "//*[@id='skulist']",
                'submit_button': "//*[@id='ensure']",
                'submit_button_icon': "//*[@id='ensure']/i",
                # 错误消息（保留原配置）
                'error_message': "//*[contains(text(),'错误') or contains(text(),'失败') or contains(text(),'异常')]",
                'timeout_close_button': "//*[@id='layui-layer1']/span/a[3]",
                'loading_indicator': "//*[contains(@class, 'loading') or contains(@class, 'layui-anim')]",
                # 成功弹窗相关元素
                'success_script_element': "/html/body/script[2]",  # 成功弹窗对应的script标签
                'success_message_keywords': ["上传成功", "处理成功", "success"]  # 成功消息关键词
            },
            'products_per_shop_per_hour': 8,
            'popup_load_delay': 3,
            'retry_attempts': 5
        }
    
    def log(self, message):
        """日志输出"""
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        log_message = f"[{timestamp}] {message}"
        self.log_signal.emit(log_message)
        
        # 确保日志文件夹存在
        if self.config.get('log_folder'):
            log_folder = self.config['log_folder']
            os.makedirs(log_folder, exist_ok=True)
            
            # 写入日志文件
            log_file = os.path.join(log_folder, f"upload_log_{datetime.now().strftime('%Y%m%d')}.txt")
            try:
                with open(log_file, 'a', encoding='utf-8') as f:
                    f.write(log_message + '\n')
            except Exception as e:
                print(f"写入日志文件失败: {str(e)}")
    
    async def start_upload(self, groups=None, config=None):
        """启动上传任务"""
        if self.is_running:
            self.log("上传任务已在运行中，无法重复启动")
            return
        
        browser_id = "product_uploader"
        module_id = "product_upload_module"
        browser = None
        context = None
        has_existing_credentials = False  # 定义变量，表示是否使用已存在的凭据
        
        try:
            # 更新配置
            if config:
                self.config.update(config)
                
                # 确保已上传SKU文件夹存在
                if self.config.get('uploaded_sku_folder'):
                    os.makedirs(self.config['uploaded_sku_folder'], exist_ok=True)
            
            self.is_running = True
            self.log("正在初始化Playwright上传器...")
            
            # 创建上传器实例
            self.uploader = ProductUploaderPlaywright()
            self.uploader.log = self.log  # 重定向日志输出
            
            # 创建上传器配置的副本，避免直接修改原始配置
            uploader_config = self.config.copy()
            
            # 从ModuleManager获取共享资源
            login_state = False
            
            # 优先从ModuleManager获取共享资源
            if hasattr(self.main_window, 'module_manager'):
                login_state = self.main_window.module_manager.get_shared_resource('login_state')
                self.log(f"从ModuleManager获取共享资源: login_state={login_state}")
            
            # 将获取到的登录状态信息添加到上传器配置中，供login_backend方法使用
            if login_state:
                uploader_config['external_login_state'] = True
            
            # 仅保留必要的登录状态配置
            self.log(f"上传器配置已更新")
            
            # 更新上传器配置
            self.uploader.config = uploader_config
            
            # 确保上传器有products_per_shop_per_hour属性
            if 'products_per_shop_per_hour' in self.uploader.config:
                self.uploader.products_per_shop_per_hour = self.uploader.config['products_per_shop_per_hour']
            
            # 如果有分组信息，直接使用
            if groups:
                self.log(f"使用提供的分组信息，共{len(groups)}个分组")
            else:
                # 否则按LICENSE分组
                self.log("未提供分组信息，正在按LICENSE自动分组...")
                groups = self.group_files_by_license()
                if not groups:
                    self.log("未找到任何库存文件，上传任务终止")
                    self.is_running = False
                    return
            
            # 优先使用从ModuleManager获取的浏览器实例
            browser = None
            context = None
            
            if hasattr(self.main_window, 'module_manager'):
                browser = self.main_window.module_manager.get_shared_resource('browser')
                context = self.main_window.module_manager.get_shared_resource('context')
                
                if browser and context:
                    self.log("成功获取登录模块共享的浏览器实例")
            
            # 如果没有获取到共享浏览器实例，再从浏览器池获取
            if not browser or not context:
                self.log("正在从浏览器池管理器获取共享浏览器实例...")
                browser_result = await get_shared_browser(browser_id, module_id)
                if not browser_result:
                    self.log("获取共享浏览器实例失败，尝试创建新实例...")
                    # 如果获取失败，使用create_browser方法创建一个新实例
                    manager = await get_browser_pool_manager()
                    browser_result = await manager.create_browser(browser_id)
                    if not browser_result:
                        self.log("创建浏览器实例失败，上传任务终止")
                        self.is_running = False
                        return
                    # 标记该实例被当前模块使用
                    await manager.release_browser(browser_id, module_id)
                    await manager.get_browser(browser_id, module_id)
                
                browser, context = browser_result
            
            # 设置上传器的浏览器和上下文
            self.uploader.browser = browser
            self.uploader.context = context
            
            # 获取页面实例
            self.log("正在获取或创建页面实例...")
            page = await get_shared_page(browser_id, "upload_page", module_id)
            if not page:
                self.log("获取页面实例失败，尝试创建新页面...")
                page = await context.new_page()
            self.uploader.page = page
            
            # 设置用户代理
            user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"
            self.log(f"设置用户代理: {user_agent}")
            await self.uploader.page.set_extra_http_headers({"User-Agent": user_agent})
            
            # 禁用自动化控制检测
            self.log("设置禁用自动化控制检测脚本...")
            await self.uploader.page.context.add_init_script("""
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
            
            # 确保先访问后台地址，然后再应用认证信息
            backend_url = self.uploader.config.get("backend_url", "https://oz.wayrine.cn/Index/index.html")
            self.log(f"正在访问后台地址: {backend_url}")
            await self.uploader.page.goto(backend_url, wait_until="domcontentloaded")
            
            # 使用Cookie认证方式，无需额外处理（上传器内部已处理Cookie注入）
            self.log("使用Cookie认证方式...")
            
            # 检查登录状态
            self.log("检查登录状态...")
            # 尝试访问后台页面检查登录状态
            try:
                # 等待页面加载完成
                await self.uploader.page.wait_for_timeout(3000)
                
                # 检查页面URL以判断是否已登录
                current_url = self.uploader.page.url
                self.log(f"当前页面URL: {current_url}")
                
                # 定义多个登录成功的检测点，提高检测准确性
                login_indicators = [
                    self.uploader.config['xpaths'].get('login_success_indicator', "//*[contains(text(),'欢迎回来') or @id='user_info']"),
                    "//*[contains(text(),'店铺管理')]",  # 检查店铺管理元素
                    "//*[contains(text(),'订单管理')]",  # 检查订单管理元素
                    "//*[contains(text(),'账户余额')]",  # 检查账户余额元素
                    "//*[contains(@class, 'user-avatar')]", # 检查用户头像
                    "//*[contains(@id, 'main-menu')]" # 检查主菜单
                ]
                
                # 记录登录检测的详细信息
                self.log(f"从ModuleManager获取的登录状态: {login_state}")
                self.log(f"正在使用以下选择器检测登录状态: {login_indicators}")
                
                # 优先使用从ModuleManager获取的login_state标志
                login_success = login_state
                
                # 对于API认证，额外检查令牌有效性
                # 使用Cookie认证方式，无需检查API令牌有效性
                # 只要ModuleManager标记为已登录且实际检查通过，就认为登录成功
                
                # 即使ModuleManager标记为已登录，也进行实际检查
                if not login_success:
                    # 尝试检查多个登录成功的标志元素
                    for indicator in login_indicators:
                        try:
                            await self.uploader.page.wait_for_selector(
                                indicator,
                                state="visible",
                                timeout=2000
                            )
                            self.log(f"检测到登录成功标志元素: {indicator}")
                            login_success = True
                            break
                        except:
                            self.log(f"未检测到登录标志元素: {indicator}")
                            continue
                
                # 只有在标志元素检测失败的情况下，才检查后台地址和cookies
                if not login_success:
                    # 如果尚未访问后台地址，访问它
                    backend_url = self.uploader.config.get("backend_url", "https://oz.wayrine.cn/Index/index.html")
                    if backend_url not in current_url:
                        self.log(f"正在访问后台地址: {backend_url}")
                        await self.uploader.page.goto(backend_url)
                        await self.uploader.page.wait_for_timeout(3000)
                        
                        # 再次尝试检测登录标志元素
                        for indicator in login_indicators:
                            try:
                                await self.uploader.page.wait_for_selector(
                                    indicator,
                                    state="visible",
                                    timeout=2000
                                )
                                self.log(f"访问后台地址后检测到登录成功标志元素: {indicator}")
                                login_success = True
                                break
                            except:
                                continue
                        
                    # 只有在标志元素检测和后台地址访问后仍未登录的情况下，才检查cookies
                    if not login_success:
                        # 检查cookies中是否包含认证信息
                        current_cookies = await self.uploader.page.context.cookies()
                        auth_cookie_found = any('token' in cookie.get('name', '').lower() or 
                                              'session' in cookie.get('name', '').lower() or
                                              'auth' in cookie.get('name', '').lower()
                                              for cookie in current_cookies)
                        
                        if auth_cookie_found:
                            self.log("检测到包含认证信息的Cookie")
                
                if login_success:
                    self.log("成功使用已登录的浏览器资源，无需重新登录")
                    
                    # 启动浏览器关闭检查
                    if self.uploader.page:
                        # 创建一个任务来定期检查浏览器是否关闭
                        asyncio.create_task(self._check_browser_closed())
                else:
                    self.log("浏览器未登录，需要登录")
                    if not await self.uploader.login_backend():
                        self.log("登录失败，上传任务终止")
                        self.is_running = False
                        return
                    login_success = True
                
                # 将最新的登录状态更新回ModuleManager
                if hasattr(self.main_window, 'module_manager') and login_success:
                    current_cookies = await self.uploader.page.context.cookies()
                    self.main_window.module_manager.update_shared_resource('login_state', True)
                    self.main_window.module_manager.update_shared_resource('cookies', current_cookies)
                    # 获取正确的user_data_dir引用 - 从uploader实例中获取
                    user_data_dir_value = getattr(self.uploader, 'user_data_dir', None)
                    if user_data_dir_value:
                        self.main_window.module_manager.update_shared_resource('user_data_dir', user_data_dir_value)
            except Exception as e:
                self.log(f"检查登录状态时出错: {str(e)}")
                # 即使出错，也尝试使用现有的浏览器资源继续，除非是致命错误
                if 'not found' not in str(e).lower() and 'cannot' not in str(e).lower():
                    self.is_running = False
                    return
                self.log("忽略非致命错误，尝试继续上传流程")
            
            # 使用Cookie认证方式，无需检查API令牌有效性
            
            # 执行上传
            self.log("开始执行批量上传任务...")
            # 确保uploader知道groups信息
            self.uploader.groups = groups
            # 覆盖uploader的group_files_by_license方法以返回确定的分组
            self.uploader.group_files_by_license = lambda: groups
            await self.uploader.upload_products()
            
            # 刷新页面以确保下次任务正常
            self.log("上传完成，刷新页面...")
            await self.uploader.refresh_page()
            
        except Exception as e:
            self.log(f"上传过程中发生错误: {str(e)}")
        finally:
            # 关闭浏览器和释放资源
            if self.uploader:
                if not has_existing_credentials:
                    # 只有当没有使用已存在的用户数据目录时才关闭浏览器
                    self.log("正在关闭浏览器和释放资源...")
                    await self.uploader.close()
                else:
                    self.log("使用了已存在的浏览器资源，上传完成后保留浏览器实例")
                self.uploader = None
            
            self.is_running = False
            self.log("上传任务已完成")
            self.upload_finished.emit()
    
    async def stop_upload(self):
        """停止上传任务"""
        self.log("正在停止上传任务...")
        
        # 设置停止标志
        self.is_running = False
        
        # 释放资源
        await self.release_resources()
        
        self.log("上传任务已停止")
        self.upload_finished.emit()
    
    async def _check_browser_closed(self):
        """定期检查浏览器是否被关闭"""
        check_interval = 3  # 每3秒检查一次
        while self.is_running:
            try:
                # 检查页面是否还存在且可用
                if not hasattr(self, 'uploader') or not self.uploader or not self.uploader.page:
                    break
                
                # 尝试执行简单的命令来检查页面是否可用
                try:
                    await self.uploader.page.evaluate('1+1')
                    
                    # 同时检查ModuleManager中的登录状态
                    if hasattr(self.main_window, 'module_manager'):
                        login_state = self.main_window.module_manager.get_shared_resource('login_state')
                        if not login_state:
                            self.log("检测到ModuleManager中的登录状态已失效")
                            break
                except Exception as e:
                    # 如果执行失败，可能是因为浏览器已被关闭
                    self.log(f"检测到浏览器可能已被关闭: {str(e)}")
                    break
                
            except Exception as e:
                self.log(f"检查浏览器状态时出错: {str(e)}")
                break
            
            # 等待指定的检查间隔
            await asyncio.sleep(check_interval)
        
        # 如果循环结束且任务仍在运行，说明检测到浏览器关闭
        if self.is_running:
            self.log("检测到浏览器已关闭，正在更新登录状态...")
            
            # 更新ModuleManager中的登录状态
            if hasattr(self.main_window, 'module_manager'):
                self.main_window.module_manager.update_shared_resource('login_state', False)
                self.main_window.module_manager.update_shared_resource('browser', None)
                self.main_window.module_manager.update_shared_resource('cookies', None)
            
            # 发出浏览器关闭信号
            self.browser_closed_signal.emit()
            
            # 停止上传任务
            await self.stop_upload()
    
    # 注意：API认证相关方法（check_and_refresh_token和refresh_api_token）已被移除
    # 现在完全使用Cookie认证方式，无需令牌检查和刷新
    
    
    async def release_resources(self):
        """释放资源，特别是在使用共享资源的情况下"""
        try:
            browser_id = "product_uploader"
            module_id = "product_upload_module"
            page_id = "upload_page"
            
            if hasattr(self, 'uploader'):
                if hasattr(self.uploader, 'page') and self.uploader.page:
                    self.log("正在释放页面资源...")
                    try:
                        # 从页面池释放页面
                        manager = await get_browser_pool_manager()
                        await manager.close_page(browser_id, page_id)
                        self.uploader.page = None
                    except Exception as e:
                        self.log(f"释放页面时出错: {str(e)}")
                        # 如果释放失败，直接关闭页面
                        try:
                            await self.uploader.page.close()
                            self.uploader.page = None
                        except:
                            pass
                
                # 释放浏览器资源到池中，但不关闭
                if hasattr(self, 'config') and self.config.get('use_existing_user_data_dir', False):
                    self.log("使用了已存在的用户数据目录，释放浏览器到池中")
                else:
                    self.log("正在释放浏览器资源到池中...")
                    
                try:
                    # 从浏览器池释放浏览器
                    await release_shared_browser(browser_id, module_id)
                except Exception as e:
                    self.log(f"释放浏览器到池时出错: {str(e)}")
                    
                # 清空引用，但不直接关闭（由浏览器池管理器负责关闭）
                self.uploader.browser = None
                self.uploader.context = None
                
            self.log("资源已释放")
        except Exception as e:
            self.log(f"释放资源时出错: {str(e)}")
    
    def group_files_by_license(self):
        """按LICENSE分组文件"""
        stock_folder = self.config.get('stock_folder')
        if not stock_folder or not os.path.exists(stock_folder):
            self.log(f"库存文件夹不存在或未设置: {stock_folder}")
            return {}
        
        self.log(f"开始按LICENSE分组，库存文件夹: {stock_folder}")
        
        # 获取所有库存txt文件（排除已上传记录）
        stock_files = []
        for root, _, files in os.walk(stock_folder):
            for file in files:
                if file.endswith(".txt") and not (file.startswith("~\$") or "已上传" in file):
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

# 主程序测试（如果直接运行此文件）
if __name__ == "__main__":
    import sys
    from PyQt5.QtWidgets import QApplication
    
    # 创建Qt应用程序实例
    app = QApplication(sys.argv)
    
    # 创建上传器实例
    uploader = PlaywrightProductUploader()
    
    # 连接信号
    uploader.log_signal.connect(print)
    uploader.upload_finished.connect(lambda: print("上传任务完成信号已触发"))
    
    # 测试配置
    test_config = {
        'stock_folder': '自动上品/商品库存',
        'supplement_folder': '自动上品/商品补充',
        'processed_folder': '自动上品/商品补充/已处理',
        'uploaded_sku_folder': '自动上品/商品库存/已上传SKU',
        'log_folder': 'logs'
    }
    
    # 启动测试
    async def test_upload():
        # 测试分组功能
        groups = uploader.group_files_by_license()
        if groups:
            # 测试上传功能
            await uploader.start_upload(groups, test_config)
        else:
            print("没有找到分组，无法进行上传测试")
    
    # 运行测试
    try:
        print("开始测试PlaywrightProductUploader...")
        asyncio.run(test_upload())
    except Exception as e:
        print(f"测试过程中发生错误: {str(e)}")