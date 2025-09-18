import sys
import os
import time
import threading
import random
import requests
import psutil
import subprocess
from datetime import datetime
import logging
from playwright.sync_api import sync_playwright
from PyQt5.QtWidgets import QWidget, QVBoxLayout, QLabel, QLineEdit, QPushButton, QCheckBox, QMessageBox, QGroupBox, QFormLayout, QHBoxLayout
from PyQt5.QtCore import Qt, pyqtSignal, QThread, QTimer
from PyQt5.QtGui import QTextCursor, QPixmap
from 配置管理 import global_config_manager  # 导入配置管理器
from 模块基类 import BaseModule  # 导入模块基类

# 定义全局临时目录
GLOBAL_TEMP_DIR = os.path.join(os.environ.get('TEMP', 'C:\\temp'), 'playwright_temp')



# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("login_module.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('LoginModule')

class BrowserPoolManager:
    """浏览器实例池管理器，用于优化浏览器实例复用"""
    _instance = None
    _lock = threading.Lock()
    
    @classmethod
    def get_instance(cls):
        """获取单例实例"""
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance
    
    def __init__(self):
        self.pool = {}
        self.max_instances = 3  # 最大浏览器实例数
        self.instance_usage_count = {}
        self._lock = threading.RLock()
    
    def get_browser(self, user_data_dir):
        """获取浏览器实例，如果存在则复用，否则创建新实例"""
        with self._lock:
            # 如果用户数据目录已有实例且可用，则复用
            if user_data_dir in self.pool:
                browser_info = self.pool[user_data_dir]
                if browser_info['available']:
                    browser_info['available'] = False
                    self.instance_usage_count[user_data_dir] = self.instance_usage_count.get(user_data_dir, 0) + 1
                    return browser_info['browser'], browser_info['context']
            
            # 如果实例数达到上限，清理不常用的实例
            if len(self.pool) >= self.max_instances:
                self._cleanup_inactive_instances()
            
            return None, None  # 表示需要创建新实例
    
    def add_browser(self, user_data_dir, browser, context):
        """添加浏览器实例到池"""
        with self._lock:
            self.pool[user_data_dir] = {
                'browser': browser,
                'context': context,
                'available': False,
                'last_used': time.time()
            }
            self.instance_usage_count[user_data_dir] = 1
    
    def release_browser(self, user_data_dir):
        """释放浏览器实例回池"""
        with self._lock:
            if user_data_dir in self.pool:
                self.pool[user_data_dir]['available'] = True
                self.pool[user_data_dir]['last_used'] = time.time()
    
    def _cleanup_inactive_instances(self):
        """清理不活跃的浏览器实例"""
        # 获取所有可用实例并按最后使用时间排序
        available_instances = [(k, v['last_used']) for k, v in self.pool.items() if v['available']]
        available_instances.sort(key=lambda x: x[1])
        
        # 清理一半的可用实例
        instances_to_clean = len(available_instances) // 2
        for i in range(min(instances_to_clean, len(available_instances))):
            user_data_dir = available_instances[i][0]
            self._close_browser(user_data_dir)
    
    def _close_browser(self, user_data_dir):
        """关闭指定的浏览器实例"""
        if user_data_dir in self.pool:
            browser_info = self.pool[user_data_dir]
            try:
                if browser_info['context']:
                    browser_info['context'].close()
                if browser_info['browser']:
                    browser_info['browser'].close()
            except Exception as e:
                logger.error(f"关闭浏览器实例时出错: {str(e)}")
            
            # 从池中移除
            del self.pool[user_data_dir]
            if user_data_dir in self.instance_usage_count:
                del self.instance_usage_count[user_data_dir]
    
    def close_all(self):
        """关闭所有浏览器实例"""
        with self._lock:
            user_data_dirs = list(self.pool.keys())
            for user_data_dir in user_data_dirs:
                self._close_browser(user_data_dir)

class LoginThread(QThread):
    """登录线程，用于在后台执行登录操作"""
    login_success = pyqtSignal(dict)  # 传递登录结果字典，包含cookies和用户数据目录
    login_failed = pyqtSignal(str)  # 参数: 错误信息
    login_status = pyqtSignal(str)  # 参数: 状态信息
    browser_closed = pyqtSignal()  # 当浏览器窗口关闭时发射此信号
    
    def __init__(self, username, password, headless=False, browser_type='edge'):
        super().__init__()
        self.username = username
        self.password = password
        self.headless = headless
        self.browser_type = browser_type
        self.stop_flag = False
        self.browser_process_id = None
        self.user_data_dir = None
        self.context = None
        self.page = None
        self.browser = None
        self.p = None  # 保存playwright实例
        self.login_success_flag = False  # 标记是否登录成功
        self.monitoring_thread = None  # 用于监控浏览器进程的线程
        
    def run(self):
        """执行登录操作"""
        try:
            self.login_status.emit("正在初始化浏览器...")
            
            # 创建playwright实例并保存
            self.p = sync_playwright().start()
            
            # 使用全局共享的临时目录作为用户数据目录
            # 在全局目录下为每个登录会话创建子目录
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            random_str = ''.join(random.choices('abcdefghijklmnopqrstuvwxyz0123456789', k=4))
            self.user_data_dir = os.path.join(GLOBAL_TEMP_DIR, f"login_{timestamp}_{random_str}")
            logger.info(f"使用全局共享临时目录: {self.user_data_dir}")
            
            # 确保目录存在
            os.makedirs(self.user_data_dir, exist_ok=True)
            
            # 使用launch_persistent_context来创建带用户数据目录的浏览器实例
            self.context = self.p.chromium.launch_persistent_context(
                user_data_dir=self.user_data_dir,
                headless=self.headless,
                args=[
                    "--start-maximized",
                    "--disable-extensions",
                    "--disable-features=IsolateOrigins,site-per-process",
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",  # 增加稳定性
                    "--disable-gpu",  # 禁用GPU加速
                    "--single-process",  # 使用单进程模式减少资源占用
                    "--disable-dev-shm-usage"  # 禁用/dev/shm使用，防止内存问题
                ],
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
                ignore_https_errors=True  # 忽略HTTPS错误
            )
            
            # 获取浏览器实例
            self.browser = self.context.browser
            
            # 尝试保存浏览器进程ID
            try:
                # 方法1: 尝试直接从browser对象获取进程ID
                if hasattr(self.browser, 'process') and hasattr(self.browser.process, 'pid'):
                    self.browser_process_id = self.browser.process.pid
                elif hasattr(self.browser, '_process') and hasattr(self.browser._process, 'pid'):
                    self.browser_process_id = self.browser._process.pid
                else:
                    # 方法2: 通过用户数据目录查找关联的Edge进程
                    self.browser_process_id = self._find_process_by_user_data_dir(self.user_data_dir)
                
                if self.browser_process_id:
                    logger.info(f"浏览器进程已启动，PID: {self.browser_process_id}")
                else:
                    # 如果无法获取进程ID，设置为None但继续执行
                    logger.warning("无法获取浏览器进程ID")
            except Exception as e:
                self.browser_process_id = None
                logger.warning(f"获取浏览器进程ID时出错: {str(e)}")
            
            # 无论如何，创建并启动浏览器监控线程
            if not self.monitoring_thread or not self.monitoring_thread.is_alive():
                self.monitoring_thread = threading.Thread(target=self._monitor_browser_process)
                self.monitoring_thread.daemon = True  # 设置为守护线程，主线程结束时自动终止
                self.monitoring_thread.start()
                logger.info("浏览器监控线程已启动")
            
            # 在上下文中禁用自动化控制检测
            self.context.add_init_script("""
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
                
            # 创建页面
            self.page = self.context.new_page()
                
            try:
                # 导航到湾流网络登录页面
                self.login_status.emit("正在导航到登录页面...")
                self.page.goto("https://oz.wayrine.cn/Login/index.html", wait_until="networkidle", timeout=30000)
                
                # 优化：减少等待时间
                time.sleep(1)
                
                # 输入用户名和密码 - 优化选择器策略以提高速度
                self.login_status.emit("正在快速输入登录信息...")
                
                # 优化：使用更快的选择器策略，减少超时时间
                # 首先尝试使用更精确的ID选择器
                username_input_success = False
                password_input_success = False
                
                # 尝试直接使用可能的ID选择器
                try:
                    # 尝试使用ID选择器，这通常是最快的
                    self.page.fill("#username", self.username, timeout=3000)  # 减少超时到3秒
                    username_input_success = True
                except:
                    # 如果失败，尝试使用其他选择器
                    try:
                        self.page.fill("input[name='username']", self.username, timeout=3000)
                        username_input_success = True
                    except:
                        # 最后的备选方案
                        self.page.fill("input[type='text']", self.username, timeout=3000)
                        username_input_success = True
                
                # 对密码输入框执行相同的优化
                try:
                    self.page.fill("#password", self.password, timeout=3000)
                    password_input_success = True
                except:
                    try:
                        self.page.fill("input[name='password']", self.password, timeout=3000)
                        password_input_success = True
                    except:
                        self.page.fill("input[type='password']", self.password, timeout=3000)
                        password_input_success = True
                
                # 确认输入是否成功
                if username_input_success and password_input_success:
                    self.login_status.emit("登录信息输入成功")
                else:
                    self.login_status.emit("部分登录信息输入可能失败，请检查")
                    
                # 检查是否为无头模式
                if self.headless:
                    # 无头模式：从UI获取验证码并自动输入
                    self.login_status.emit("无头模式：等待从UI获取验证码...")
                    captcha_code = self._wait_for_ui_captcha()
                    if not captcha_code:
                        raise Exception("无头模式下未获取到验证码")
                    
                    # 自动输入验证码
                    self.login_status.emit(f"正在输入验证码: {captcha_code}")
                    captcha_locator = "//*[@id='verify']"
                    try:
                        self.page.fill(captcha_locator, captcha_code, timeout=5000)
                        self.login_status.emit("验证码输入成功")
                    except Exception as e:
                        raise Exception(f"验证码输入失败: {str(e)}")
                else:
                    # 非无头模式：等待用户手动输入验证码
                    self.login_status.emit("请在浏览器中查看验证码并手动输入...")
                    
                    # 等待验证码输入完成（给用户足够的时间手动输入）
                    # 使用页面上的验证码输入框元素定位
                    captcha_locator = "//*[@id='verify']"
                    last_captcha_value = ""  # 记录上一次的验证码值，用于检测变化
                    
                    # 等待验证码输入框出现
                    try:
                        self.page.wait_for_selector(captcha_locator, timeout=20000)
                            
                        # 显示提示，告知用户需要手动输入验证码
                        self.login_status.emit("验证码框已出现，请输入手机接收到的验证码...")
                        self.login_status.emit("输入完成后请按Enter键或点击登录按钮")
                        
                        # 增加登录状态检测，避免已登录还在等待验证码
                        # 设置总等待时间为60秒（增加等待时间）
                        try:
                            total_wait_time = 60
                            check_interval = 0.5  # 加快检测频率，每0.5秒检查一次
                            elapsed_time = 0
                            is_logged_in = False
                            login_attempt_made = False
                        
                        # 循环检测是否已登录或超时
                        while elapsed_time < total_wait_time:
                            if self.stop_flag or is_logged_in:
                                break
                        
                            try:
                                # 检查页面是否仍然存在（避免导航导致的上下文销毁错误）
                                if not hasattr(self, 'page') or not self.page or self.page.is_closed():
                                    self.login_status.emit("页面已关闭或导航中...")
                                    time.sleep(check_interval)
                                    elapsed_time += check_interval
                                    continue
                                
                                # 检查验证码输入框是否仍然存在
                                if self.page.locator(captcha_locator).count() > 0:
                                    try:
                                        # 获取当前验证码输入框的值
                                        current_captcha_value = self.page.input_value(captcha_locator)
                                        
                                        # 检测验证码输入变化
                                        if current_captcha_value and current_captcha_value != last_captcha_value:
                                            self.login_status.emit("检测到验证码输入: {}".format(current_captcha_value))
                                            last_captcha_value = current_captcha_value
                                     
                                        # 检查是否输入了6位数字验证码，如果是则自动提交登录
                                        if current_captcha_value and len(current_captcha_value) == 6 and current_captcha_value.isdigit():
                                            self.login_status.emit("检测到6位数字验证码，自动提交登录...")
                                            # 添加2秒反应时间，确保用户有时间确认输入
                                            time.sleep(2)
                                            # 设置登录尝试标志，避免重复提交
                                            login_attempt_made = True
                                            break  # 退出循环，让代码继续执行到登录按钮点击部分
                                    except:
                                        pass  # 无法获取验证码值不影响继续检测
                            
                                # 尝试检查是否存在登录成功后的指定元素
                                try:
                                    # 使用用户指定的元素选择器进行检测
                                    specified_selectors = [
                                        "//*[@id='side-menu']/li[2]/a/span[1]",  # 店铺管理
                                        "//*[@id='side-menu']/li[3]/a/span[1]",  # 订单管理
                                        "//*[@id='side-menu']/li[11]/a/span[1]",  # 系统管理
                                        "/html/body/div[2]/div[2]/div/div[2]/div[1]/div[1]/div/div/div[1]/div",  # 账户余额
                                        "/html/body/div[2]/div[2]/div/div[2]/div[1]/div[2]/div"  # 系统公告
                                    ]
                                    
                                    # 检查任意一个指定元素是否存在
                                    for selector in specified_selectors:
                                        try:
                                            if self.page.locator(selector).count() > 0:
                                                # 根据选择器判断元素类型
                                                if "side-menu" in selector:
                                                    element_name = "菜单导航"  # 侧边栏菜单项
                                                elif "账户余额" in selector:
                                                    element_name = "账户余额"
                                                else:
                                                    element_name = "系统公告"
                                                    
                                                self.login_status.emit(f"检测到{element_name}元素，登录成功！")
                                                is_logged_in = True
                                                break
                                        except:
                                            continue  # 单个选择器失败继续尝试下一个
                                except Exception as element_check_error:
                                    self.login_status.emit(f"元素检测过程出错: {str(element_check_error)}")
                                
                                # 检查是否有登录操作发生（通过网络请求或元素变化）
                                try:
                                    # 获取当前的网络请求数量（作为简单的登录操作检测）
                                    current_requests = len(self.page.requests)
                                    if current_requests > 20 and not login_attempt_made:  # 假设初始请求数量小于20
                                        self.login_status.emit("检测到网络请求增加，可能正在登录...")
                                        login_attempt_made = True
                                except:
                                    pass
                            except Exception as check_error:
                                logger.warning("登录状态检测出错: {}".format(str(check_error)))
                                # 如果是执行上下文销毁错误，特别处理
                                if "Execution context was destroyed" in str(check_error):
                                    self.login_status.emit("页面正在导航，重新检查...")
                                
                                # 等待一段时间再继续检测
                                time.sleep(check_interval)
                                elapsed_time += check_interval
                        
                    except Exception as captcha_wait_error:
                        self.login_status.emit(f"等待验证码时出错: {str(captcha_wait_error)}")
                        raise Exception("验证码等待失败")
                    
                    # 如果已经检测到登录成功，直接处理登录结果
                    if is_logged_in:
                        self.login_status.emit("已成功登录，跳过手动提交步骤！")
                        # 设置登录成功标志
                        self.login_success_flag = True
                        # 获取登录后的Cookies
                        cookies = self.context.cookies()
                        logger.info("登录成功，获取到 {} 个Cookies".format(len(cookies)))
                        
                        # 创建结果字典，包含浏览器实例供其他模块共享
                        result = {
                            'cookies': cookies,
                            'user_data_dir': self.user_data_dir,
                            'browser': self.browser,
                            'context': self.context,
                            'playwright': self.p  # 添加Playwright实例
                        }
                        
                        # 保存浏览器实例到线程属性中，供登录模块访问
                        self.cookies = cookies
                        
                        self.login_status.emit("登录成功，正在准备返回结果...")
                        # 发射登录成功信号
                        self.login_success.emit(result)
                    else:
                        try:
                            # 点击登录按钮 - 增加更多的选择器策略
                            self.login_status.emit("正在提交登录请求...")
                              
                            # 定义登录状态检测函数 - 改进为持续检测
                            def check_login_status():
                                self.login_status.emit("正在持续检测登录状态...")
                                
                                # 持续检测一段时间（最长10秒），每秒检查一次
                                max_wait_time = 10  # 最大等待时间（秒）
                                check_interval = 1   # 检测间隔（秒）
                                total_waited = 0
                                
                                while total_waited < max_wait_time and not self.login_success_flag:
                                    try:
                                        # 检查页面是否仍然存在
                                        if not hasattr(self, 'page') or not self.page or self.page.is_closed():
                                            time.sleep(check_interval)
                                            total_waited += check_interval
                                            continue
                                        
                                        # 使用用户指定的元素选择器进行检测
                                        specified_selectors = [
                                            "//*[@id='side-menu']/li[2]/a/span[1]",  # 店铺管理
                                            "//*[@id='side-menu']/li[3]/a/span[1]",  # 订单管理
                                            "//*[@id='side-menu']/li[11]/a/span[1]",  # 系统管理
                                            "/html/body/div[2]/div[2]/div/div[2]/div[1]/div[1]/div/div/div[1]/div",  # 账户余额
                                            "/html/body/div[2]/div[2]/div/div[2]/div[1]/div[2]/div"  # 系统公告
                                        ]
                                        
                                        # 检查任意一个指定元素是否存在
                                        login_success = False
                                        found_selector = ""
                                        for selector in specified_selectors:
                                            try:
                                                if self.page.locator(selector).count() > 0:
                                                    login_success = True
                                                    found_selector = selector
                                                    break
                                            except:
                                                continue  # 单个选择器失败继续尝试下一个
                                        
                                        if login_success:
                                            # 根据选择器判断元素类型
                                            if "side-menu" in found_selector:
                                                element_name = "菜单导航"
                                            elif "账户余额" in found_selector:
                                                element_name = "账户余额"
                                            else:
                                                element_name = "系统公告"
                                                
                                            self.login_status.emit(f"检测到{element_name}元素，登录成功！")
                                            # 设置登录成功标志
                                            self.login_success_flag = True
                                                  
                                            # 获取登录后的Cookies
                                            cookies = self.context.cookies()
                                            logger.info("登录成功，获取到 {} 个Cookie".format(len(cookies)))
                                                  
                                            # 创建结果字典，包含浏览器实例供其他模块共享
                                            result = {
                                                'cookies': cookies,
                                                'user_data_dir': self.user_data_dir,
                                                'browser': self.browser,
                                                'context': self.context,
                                                'playwright': self.p  # 添加Playwright实例
                                            }
                                            
                                            # 保存浏览器实例到线程属性中，供登录模块访问
                                            self.cookies = cookies
                                                  
                                            # 发射登录成功信号
                                            self.login_success.emit(result)
                                            break  # 成功检测到登录状态后退出循环
                                    except Exception as element_check_error:
                                        self.login_status.emit(f"元素检测过程出错: {str(element_check_error)}")
                                    
                                    # 等待一段时间后再次检测
                                    time.sleep(check_interval)
                                    total_waited += check_interval
                                
                                # 如果超时仍未检测到登录成功
                                if not self.login_success_flag:
                                    self.login_status.emit("登录状态检测超时")
                                    
                            # 尝试使用多种选择器点击登录按钮，特别是用户提到的ID选择器
                            login_clicked = False
                            login_selectors = [
                                "//*[@id='login']",  # 用户提到的选择器
                                "#login",  # 简化的ID选择器
                                "button[type='submit']",  # 原有的按钮选择器
                                "input[type='submit']",  # 原有的输入按钮选择器
                                "button:has-text('登录')",  # 包含文本'登录'的按钮
                                "form#loginForm button",  # 表单内的按钮
                                "form#loginForm input[type='submit']"  # 表单内的提交输入框
                            ]
                               
                            for selector in login_selectors:
                                if login_clicked:
                                    break
                                try:
                                    self.login_status.emit("尝试使用选择器: {}".format(selector))
                                    self.page.click(selector, timeout=3000)  # 减少超时时间至3秒
                                    login_clicked = True
                                    self.login_status.emit("成功使用选择器 '{}' 点击登录按钮".format(selector))
                                    # 立即检测登录状态
                                    self.login_status.emit("正在检测登录状态...")
                                    check_login_status()
                                    break
                                except:
                                    self.login_status.emit("选择器 '{}' 定位失败，尝试下一个...".format(selector))
                                  
                            if not login_clicked:
                                self.login_status.emit("所有登录按钮选择器都失败，尝试通过JavaScript触发提交...")
                                try:
                                    # 尝试通过JavaScript触发表单提交
                                    self.page.evaluate("document.getElementById('loginForm')?.submit()")
                                    self.login_status.emit("已尝试通过JavaScript提交表单")
                                    # 立即检测登录状态
                                    self.login_status.emit("正在检测登录状态...")
                                    check_login_status()
                                except:
                                    self.login_status.emit("JavaScript表单提交也失败，正在检查登录状态...")
                                    check_login_status()
                        except Exception as submit_error:
                            error_msg = "登录提交过程出错: {}".format(str(submit_error))
                            logger.warning(error_msg)
                            self.login_status.emit(error_msg)
                            self.login_failed.emit(error_msg)
                except Exception as captcha_error:
                    error_msg = "验证码处理过程中发生错误: {}".format(str(captcha_error))
                    logger.error(error_msg)
                    self.login_status.emit(error_msg)
                    raise Exception("验证码处理失败")
            except Exception as inner_error:
                # 捕获内部异常并记录
                inner_error_msg = "登录过程中的具体错误: {}".format(str(inner_error))
                logger.error(inner_error_msg)
                self.login_status.emit(inner_error_msg)
                self.login_failed.emit(inner_error_msg)
                
        except Exception as e:
            error_msg = "登录过程中发生错误: {}".format(str(e))
            logger.error(error_msg)
            self.login_status.emit(error_msg)
            self.login_failed.emit(error_msg)
        finally:
            # 确保在所有异常路径中释放资源
            # 登录成功时不清理资源，让浏览器保持打开状态
            if not self.login_success_flag:
                try:
                    self._cleanup_edge_processes()
                except Exception as cleanup_error:
                    logger.error("资源清理过程中发生错误: {}".format(str(cleanup_error)))

    def _find_process_by_user_data_dir(self, user_data_dir):
        """通过用户数据目录查找关联的Edge进程ID"""
        try:
            # 获取所有运行中的msedge.exe进程
            tasklist_cmd = "tasklist /FI \"IMAGENAME eq msedge.exe\" /FO CSV /NH"
            result = subprocess.run(tasklist_cmd, shell=True, capture_output=True, text=True)
            
            # 解析结果
            lines = result.stdout.strip().split('\n')
            for line in lines:
                if line.strip():
                    # 解析CSV行
                    try:
                        # 尝试使用csv模块解析
                        import csv
                        import io
                        reader = csv.reader(io.StringIO(line))
                        for row in reader:
                            if len(row) >= 2:
                                pid = row[1].strip()
                                # 检查该进程的命令行参数是否包含用户数据目录
                                wmic_cmd = f"wmic process where ProcessId={pid} get CommandLine /format:list"
                                cmd_output = subprocess.run(wmic_cmd, shell=True, capture_output=True, text=True, timeout=2)
                                if user_data_dir in cmd_output.stdout:
                                    return int(pid)
                    except:
                        # 如果csv解析失败，尝试简单字符串处理
                        parts = line.split(',')
                        if len(parts) >= 2:
                            # 提取PID (去掉可能的引号)
                            pid_part = parts[1].strip('"')
                            try:
                                pid = int(pid_part)
                                # 检查该进程的命令行参数是否包含用户数据目录
                                wmic_cmd = f"wmic process where ProcessId={pid} get CommandLine /format:list"
                                cmd_output = subprocess.run(wmic_cmd, shell=True, capture_output=True, text=True, timeout=2)
                                if user_data_dir in cmd_output.stdout:
                                    return pid
                            except ValueError:
                                pass
        except Exception as e:
            logger.error("查找进程时出错: {}".format(str(e)))
        
        # 如果未找到匹配的进程，返回None
        return None

    def _wait_for_ui_captcha(self):
        """等待UI中的验证码输入（无头模式使用）"""
        import time
        max_wait_time = 30  # 最大等待30秒
        check_interval = 0.5  # 每0.5秒检查一次
        elapsed_time = 0
        
        self.login_status.emit("请在程序界面中输入验证码...")
        
        while elapsed_time < max_wait_time and not self.stop_flag:
            try:
                # 通过信号获取UI中的验证码
                if hasattr(self, 'captcha_code') and self.captcha_code:
                    code = self.captcha_code.strip()
                    if code and len(code) >= 4:  # 验证码至少4位
                        self.login_status.emit(f"获取到验证码: {code}")
                        return code
                
                time.sleep(check_interval)
                elapsed_time += check_interval
                
                # 每5秒提示一次
                if int(elapsed_time) % 5 == 0 and elapsed_time > 0:
                    self.login_status.emit(f"等待验证码输入... ({int(elapsed_time)}/{max_wait_time}秒)")
                    
            except Exception as e:
                self.login_status.emit(f"等待验证码时出错: {str(e)}")
                time.sleep(check_interval)
                elapsed_time += check_interval
        
        if elapsed_time >= max_wait_time:
            self.login_status.emit("等待验证码超时")
        return None

    def stop(self):
        """停止登录线程"""
        self.stop_flag = True
        # 强制清理资源
        self._cleanup_edge_processes()
        
    def _cleanup_edge_processes(self):
        """清理程序资源"""
        try:
            # 关闭页面（如果存在）
            if hasattr(self, 'page') and self.page:
                try:
                    self.page.close()
                    self.page = None
                except Exception as e:
                    logger.warning("关闭页面时出错: {}".format(str(e)))
                    
            # 关闭浏览器上下文（如果存在）
            if hasattr(self, 'context') and self.context:
                try:
                    self.context.close()
                    self.context = None
                except Exception as e:
                    logger.warning("关闭浏览器上下文时出错: {}".format(str(e)))
                    
            # 关闭浏览器实例（如果存在）
            if hasattr(self, 'browser') and self.browser:
                try:
                    self.browser.close()
                    self.browser = None
                except Exception as e:
                    logger.warning("关闭浏览器时出错: {}".format(str(e)))
                    
            # 清理用户数据目录相关变量
            if hasattr(self, 'user_data_dir'):
                self.user_data_dir = None
                
            # 清理浏览器进程ID
            if hasattr(self, 'browser_process_id'):
                self.browser_process_id = None
                
            logger.info("已清理登录线程资源")
        except Exception as general_error:
            logger.error(f"资源清理过程中发生一般错误: {str(general_error)}")

    def _monitor_browser_process(self):
        """监控浏览器进程，当浏览器进程关闭时发出信号"""
        try:
            # 设置检查间隔（秒）
            check_interval = 2
            
            # 当登录线程运行且未设置停止标志时持续监控
            while not self.stop_flag:
                time.sleep(check_interval)
                
                # 如果没有有效的进程ID，继续等待
                if not self.browser_process_id:
                    continue
                
                try:
                    # 使用psutil检查进程是否存在
                    process = psutil.Process(self.browser_process_id)
                    
                    # 检查进程是否仍在运行
                    if not process.is_running():
                        logger.info(f"浏览器进程已关闭，PID: {self.browser_process_id}")
                        self.browser_closed.emit()
                        break
                    
                    # 检查进程是否响应
                    try:
                        # 尝试获取进程状态，如果无法获取，说明进程可能已经挂起
                        status = process.status()
                        if status in [psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD]:
                            logger.warning(f"浏览器进程状态异常: {status}")
                            self.browser_closed.emit()
                            break
                    except:
                        # 无法获取状态，假设进程已异常
                        logger.warning(f"无法获取浏览器进程状态，假设进程已异常")
                        self.browser_closed.emit()
                        break
                    
                    # 另外使用Windows命令行工具验证进程是否存在
                    try:
                        tasklist_cmd = f"tasklist /FI \"PID eq {self.browser_process_id}\""
                        result = subprocess.run(tasklist_cmd, shell=True, capture_output=True, text=True, timeout=2)
                        
                        # 如果命令行结果中不包含进程ID，说明进程已关闭
                        if str(self.browser_process_id) not in result.stdout:
                            logger.info(f"通过tasklist确认浏览器进程已关闭")
                            self.browser_closed.emit()
                            break
                    except:
                        # 命令执行失败，继续使用psutil的结果
                        pass
                    
                except psutil.NoSuchProcess:
                    # 进程不存在，已关闭
                    logger.info(f"浏览器进程不存在，已关闭")
                    self.browser_closed.emit()
                    break
                except Exception as e:
                    # 其他错误，记录但继续监控
                    logger.warning(f"监控浏览器进程时出错: {str(e)}")
                    
        except Exception as e:
            logger.error(f"浏览器进程监控线程异常: {str(e)}")

class LoginModule(BaseModule):
    """登录模块，负责用户登录和会话管理"""
    login_completed = pyqtSignal(bool, str)  # 参数: 是否成功, 消息
    status_updated = pyqtSignal(str)  # 添加状态更新信号
    captcha_required = pyqtSignal()  # 需要验证码信号
    
    def __init__(self, main_window, config):
        super().__init__(main_window, config)
        self.is_logged_in = False
        self.login_thread = None
        # 确保使用正确的logger
        self.logger = logging.getLogger('LoginModule')
        # 添加对全局event_types的引用
        from 模块基类 import event_types
        self.event_types = event_types
        
        # 登录重试相关配置
        self.max_retry_count = 3  # 最大重试次数
        self.current_retry_count = 0  # 当前重试次数
        self.retry_interval = 3000  # 重试间隔(毫秒)
        
        # 加载保存的登录信息
        self.load_saved_credentials()
        
        # 尝试从本地加载认证信息
        self.load_auth_info()
        
        # 额外设置信号连接
        self.setup_signals_extra()
        
        # 当前使用Cookie认证方式，不需要通过API令牌检查登录状态
        # 登录状态将在实际操作时根据浏览器Cookie自动确定
        
    def setup_signals_extra(self):
        """设置额外的信号连接"""
        # 连接status_updated信号到update_status方法
        self.status_updated.connect(self.update_status)
        
    def init_ui(self):
        """初始化登录模块UI"""
        layout = QVBoxLayout(self)
        layout.setSpacing(20)
        layout.setContentsMargins(20, 20, 20, 20)
        
        # 创建登录表单组
        login_group = QGroupBox("🔐 用户登录")
        login_group.setStyleSheet("""
            QGroupBox {
                font-weight: 600;
                font-size: 16px;
                color: #495057;
                border: 2px solid #dee2e6;
                border-radius: 10px;
                margin-top: 10px;
                padding-top: 15px;
                background: white;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 15px;
                padding: 0 10px 0 10px;
                background: white;
            }
        """)
        login_layout = QFormLayout()
        login_layout.setSpacing(15)
        login_layout.setContentsMargins(20, 20, 20, 20)
        
        # 用户名输入框
        username_label = QLabel("👤 用户名:")
        username_label.setStyleSheet("font-weight: 600; color: #495057; font-size: 14px;")
        self.username_input = QLineEdit()
        self.username_input.setStyleSheet("""
            QLineEdit {
                padding: 12px 16px;
                border: 2px solid #dee2e6;
                border-radius: 8px;
                background: white;
                font-size: 14px;
                min-height: 20px;
            }
            QLineEdit:hover {
                border-color: #007bff;
            }
            QLineEdit:focus {
                border-color: #007bff;
                outline: none;
            }
        """)
        self.username_input.setPlaceholderText("请输入用户名")
        login_layout.addRow(username_label, self.username_input)
        
        # 密码输入框
        password_label = QLabel("🔒 密码:")
        password_label.setStyleSheet("font-weight: 600; color: #495057; font-size: 14px;")
        self.password_input = QLineEdit()
        self.password_input.setStyleSheet("""
            QLineEdit {
                padding: 12px 16px;
                border: 2px solid #dee2e6;
                border-radius: 8px;
                background: white;
                font-size: 14px;
                min-height: 20px;
            }
            QLineEdit:hover {
                border-color: #007bff;
            }
            QLineEdit:focus {
                border-color: #007bff;
                outline: none;
            }
        """)
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.setPlaceholderText("请输入密码")
        login_layout.addRow(password_label, self.password_input)
        
        # 验证码区域
        verify_label = QLabel("🔢 验证码:")
        verify_label.setStyleSheet("font-weight: 600; color: #495057; font-size: 14px;")
        verify_layout = QHBoxLayout()
        verify_layout.setSpacing(10)
        
        # 验证码输入框
        self.verify_input = QLineEdit()
        self.verify_input.setStyleSheet("""
            QLineEdit {
                padding: 12px 16px;
                border: 2px solid #dee2e6;
                border-radius: 8px;
                background: white;
                font-size: 14px;
                min-height: 20px;
                max-width: 120px;
            }
            QLineEdit:hover {
                border-color: #007bff;
            }
            QLineEdit:focus {
                border-color: #007bff;
                outline: none;
            }
        """)
        self.verify_input.setPlaceholderText("请输入验证码")
        self.verify_input.setMaximumWidth(120)
        verify_layout.addWidget(self.verify_input)
        
        # 验证码图片
        self.verify_image_label = QLabel()
        self.verify_image_label.setFixedSize(120, 40)  # 设置固定尺寸，减小显示大小
        self.verify_image_label.setAlignment(Qt.AlignCenter)
        self.verify_image_label.setStyleSheet("""
            QLabel {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #f8f9fa, stop:1 #e9ecef);
                border: 2px solid #dee2e6;
                border-radius: 8px;
                color: #6c757d;
                font-weight: 600;
                font-size: 12px;
            }
            QLabel:hover {
                border-color: #007bff;
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #e3f2fd, stop:1 #f3e5f5);
            }
        """)
        self.verify_image_label.setText("点击刷新")
        self.verify_image_label.setCursor(Qt.PointingHandCursor)
        self.verify_image_label.mousePressEvent = self.on_verify_image_clicked
        self.verify_image_label.setScaledContents(True)
        
        verify_layout.addWidget(self.verify_image_label)
        login_layout.addRow(verify_label, verify_layout)
        
        # 添加Enter键触发登录
        self.username_input.returnPressed.connect(self.on_login_clicked)
        self.password_input.returnPressed.connect(self.on_login_clicked)
        self.verify_input.returnPressed.connect(self.on_login_clicked)
        
        # 记住密码复选框
        self.remember_password_check = QCheckBox("记住密码")
        login_layout.addRow(self.remember_password_check)
        
        # 设置表单组布局
        login_group.setLayout(login_layout)
        layout.addWidget(login_group)
        
        # 创建按钮布局
        button_layout = QHBoxLayout()
        
        # 登录按钮
        self.login_button = QPushButton("🚀 登录")
        self.login_button.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #007bff, stop:1 #0056b3);
                color: white;
                border: none;
                padding: 15px 30px;
                border-radius: 8px;
                font-weight: 600;
                font-size: 16px;
                min-height: 20px;
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #0056b3, stop:1 #004085);
                transform: translateY(-2px);
            }
            QPushButton:pressed {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #004085, stop:1 #003d82);
                transform: translateY(0px);
            }
            QPushButton:disabled {
                background: #6c757d;
                color: #adb5bd;
            }
        """)
        self.login_button.clicked.connect(self.on_login_clicked)
        button_layout.addWidget(self.login_button)
        
        # 退出登录按钮
        self.logout_button = QPushButton("🚪 退出登录")
        self.logout_button.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #dc3545, stop:1 #c82333);
                color: white;
                border: none;
                padding: 15px 30px;
                border-radius: 8px;
                font-weight: 600;
                font-size: 16px;
                min-height: 20px;
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #c82333, stop:1 #bd2130);
                transform: translateY(-2px);
            }
            QPushButton:pressed {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #bd2130, stop:1 #b21f2d);
                transform: translateY(0px);
            }
            QPushButton:disabled {
                background: #6c757d;
                color: #adb5bd;
            }
        """)
        self.logout_button.clicked.connect(self.on_logout_clicked)
        self.logout_button.setEnabled(False)  # 初始禁用
        button_layout.addWidget(self.logout_button)
        
        # 添加按钮布局到主布局
        layout.addLayout(button_layout)
        
        # 状态标签
        self.status_label = QLabel("💡 请输入登录信息")
        self.status_label.setStyleSheet("""
            QLabel {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #e3f2fd, stop:1 #f3e5f5);
                border: 2px solid #bbdefb;
                border-radius: 8px;
                padding: 15px;
                color: #1976d2;
                font-weight: 600;
                font-size: 14px;
            }
        """)
        self.status_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.status_label)
        
        # 调整布局间距
        layout.setSpacing(10)
        layout.setContentsMargins(10, 10, 10, 10)
    
    def on_verify_image_clicked(self, event):
        """处理验证码图片点击事件，刷新验证码"""
        self.logger.info("刷新验证码图片")
        try:
            # 验证码图片URL，来自login_page_debug.html
            captcha_url = "https://oz.wayrine.cn/Login/verify.html"
            # 添加随机参数防止缓存
            random_param = random.random()
            full_url = f"{captcha_url}?c={random_param}"
            
            self.logger.info(f"请求验证码图片: {full_url}")
            
            # 下载验证码图片
            response = requests.get(full_url)
            if response.status_code == 200:
                # 记录响应头信息，用于调试
                self.logger.info(f"验证码图片响应头: {dict(response.headers)}")
                
                # 加载图片到QPixmap
                pixmap = QPixmap()
                pixmap.loadFromData(response.content)
                
                if pixmap.isNull():
                    self.logger.error("验证码图片加载失败: 无效的图片数据")
                    self.verify_image_label.setText("验证码加载失败")
                else:
                    self.logger.info(f"成功加载验证码图片，尺寸: {pixmap.width()}x{pixmap.height()}")
                    
                    # 调整图片大小以适应标签，优化缩放效果
                    scaled_pixmap = pixmap.scaled(
                        self.verify_image_label.size(), 
                        Qt.KeepAspectRatio, 
                        Qt.SmoothTransformation
                    )
                    
                    # 显示图片
                    self.verify_image_label.setPixmap(scaled_pixmap)
                    # 清空文本
                    self.verify_image_label.setText("")
            else:
                self.logger.error(f"获取验证码图片失败，状态码: {response.status_code}")
                self.logger.error(f"响应内容: {response.text[:100]}...")
                self.verify_image_label.setText("无法加载验证码")
        except Exception as e:
            self.logger.error(f"刷新验证码图片时出错: {str(e)}")
            self.logger.exception("异常详细信息")
            self.verify_image_label.setText(f"验证码 {random.randint(1000, 9999)}")
        
        # 清空输入框
        self.verify_input.clear()
    
    def load_saved_credentials(self):
        """加载保存的登录凭据"""
        try:
            # 从配置管理器获取登录配置
            login_config = global_config_manager.get_config('login')
            
            if login_config:
                self.username_input.setText(login_config.get('username', ''))
                self.remember_password_check.setChecked(login_config.get('remember_password', False))
                
                # 如果选择了记住密码，加载密码
                if login_config.get('remember_password', False):
                    self.password_input.setText(login_config.get('password', ''))
                    
                # 自动登录功能已禁用，因为需要验证码
                # 即使配置中存在自动登录设置，也不再执行自动登录
                # if login_config.get('auto_login', False) and self.username_input.text() and self.password_input.text():
                #     QTimer.singleShot(1000, self.on_login_clicked)
        except Exception as e:
            self.logger.error(f"加载保存的凭据时出错: {str(e)}")
    
    def load_auth_info(self):
        """加载认证信息"""
        # 当前使用Cookie认证方式，不需要加载API认证信息
        # Cookie将在浏览器启动时自动加载
    
    def save_credentials(self):
        """保存登录凭据"""
        try:
            # 构建登录配置字典 - 移除了auto_login字段，因为不再支持自动登录
            login_config = {
                'username': self.username_input.text(),
                'remember_password': self.remember_password_check.isChecked()
            }
            
            # 如果选择了记住密码，保存密码
            if self.remember_password_check.isChecked():
                login_config['password'] = self.password_input.text()
            else:
                login_config['password'] = ''
                
            # 保存配置到配置管理器
            global_config_manager.set_configs('login', login_config)
            global_config_manager.save_config()
            
            self.logger.info("登录凭据已保存")
        except Exception as e:
            self.logger.error(f"保存登录凭据时出错: {str(e)}")
    

    
    def on_login_success(self, auth_info):
        """处理登录成功事件"""
        # 登录成功后重置重试计数器
        self.current_retry_count = 0
        
        self.is_logged_in = True
        self.login_button.setEnabled(False)  # 登录成功后禁用登录按钮
        self.logout_button.setEnabled(True)  # 启用退出按钮
        
        try:
            # 获取用户名（从输入框或认证信息中）
            username = self.username_input.text().strip()
            if auth_info and 'user_info' in auth_info and auth_info['user_info'] and 'username' in auth_info['user_info']:
                username = auth_info['user_info']['username']
            
            # 从登录线程中获取浏览器实例和上下文信息
            browser = None
            context = None
            cookies = []
            user_data_dir = None
            
            # 尝试从登录线程获取浏览器资源
            if hasattr(self, 'login_thread') and self.login_thread:
                browser = getattr(self.login_thread, 'browser', None)
                context = getattr(self.login_thread, 'context', None)
                cookies = getattr(self.login_thread, 'cookies', [])
                user_data_dir = getattr(self.login_thread, 'user_data_dir', None)
                
                # 如果登录线程中有cookies，使用它们
                if hasattr(self.login_thread, 'context') and self.login_thread.context:
                    try:
                        cookies = self.login_thread.context.cookies()
                        self.logger.info(f"从登录线程获取到 {len(cookies)} 个Cookie")
                    except Exception as e:
                        self.logger.warning(f"从登录线程获取Cookie失败: {str(e)}")
            
            # 更新模块管理器中的共享资源
            if hasattr(self.main_window, 'module_manager'):
                # 更新登录状态
                self.main_window.module_manager.update_shared_resource('login_state', True)
                
                # 保存浏览器实例和上下文
                if browser:
                    self.main_window.module_manager.update_shared_resource('browser', browser)
                    self.logger.info("已保存浏览器实例到共享资源")
                
                if context:
                    self.main_window.module_manager.update_shared_resource('context', context)
                    self.logger.info("已保存浏览器上下文到共享资源")
                
                # 保存Cookie信息
                if cookies:
                    self.main_window.module_manager.update_shared_resource('cookies', cookies)
                    self.logger.info(f"已保存 {len(cookies)} 个Cookie到共享资源")
                
                # 保存用户数据目录
                if user_data_dir:
                    self.main_window.module_manager.update_shared_resource('user_data_dir', user_data_dir)
                    self.logger.info(f"已保存用户数据目录: {user_data_dir}")
                
                # 保存用户信息
                user_info = {'username': username}
                self.main_window.module_manager.update_shared_resource('user_info', user_info)
                
                # 保存Playwright实例
                if hasattr(self, 'login_thread') and self.login_thread and hasattr(self.login_thread, 'p'):
                    self.main_window.module_manager.update_shared_resource('playwright_manager', self.login_thread.p)
                    self.logger.info("已保存Playwright实例到共享资源")
                
                # 保存认证信息，包括token和用户信息
                # 检查auth_info是否包含token信息
                token = auth_info.get('token')
                refresh_token = auth_info.get('refresh_token')
                
                # 获取当前时间戳作为token的一部分，确保其唯一性
                timestamp = str(int(time.time()))
                
                # 详细记录auth_info结构，以便调试
                self.logger.debug(f"登录响应数据结构: {auth_info}")
                
                # 处理基于cookie的登录情况 - 增强版登录成功检测
                if not token:
                    # 检查多种登录成功标识（根据日志发现的实际响应格式调整）
                    # 从日志看到实际响应格式是: {'code': 1, 'msg': '登录成功', 'data': '', 'url': 'https://oz.wayrine.cn/Index/index.html', 'wait': 3}
                    is_login_success = (
                        auth_info.get('code') == 1 or 
                        auth_info.get('success') or 
                        auth_info.get('status') == 'success' or
                        (auth_info.get('msg') and '成功' in auth_info.get('msg')) or
                        ('登录成功' in str(auth_info))
                    )
                    
                    if is_login_success:
                        self.logger.info(f"基于cookie的登录成功")
                        # 不再创建临时认证令牌，上品模块将直接使用Cookie
                        token = None
                    else:
                        self.logger.warning(f"登录响应中未包含认证令牌且登录状态不明确: {auth_info}")
                        token = None
                
                # 共享实际的登录状态和用户信息，不再依赖临时认证令牌
                if token:
                    # 当前实现以Cookie为主，token仅记录日志以便排查
                    self.logger.info("检测到token（当前以Cookie为主），已忽略token注入")
                
                self.logger.info(f"已保存认证信息，用户: {username}")
            
            # 发送登录完成信号
            self.login_completed.emit(True, "登录成功")
            
            # 发送状态更新信号
            self.status_updated.emit(f"已登录: {username}")
            
            # 发送模块间通信信号 - 登录状态变更
            self.publish_event(self.event_types['LOGIN_STATUS_CHANGED'], {
                'login_state': True,
                'message': '用户登录成功',
                'username': username,
                'timestamp': datetime.now().isoformat(),
                'auth_info': auth_info,
                'cookies': cookies,
                'user_data_dir': user_data_dir
            })
            
            self.logger.info(f"用户 {username} 登录成功")
        except Exception as e:
            error_msg = f"处理登录成功信息时出错: {str(e)}"
            self.logger.error(error_msg)
            # 发送登录失败信号
            self.login_completed.emit(False, error_msg)
            # 发送状态更新信号
            self.status_updated.emit(f"登录失败: {error_msg}")
            QMessageBox.critical(self, "登录失败", error_msg)
            self.is_logged_in = False
            self.login_button.setEnabled(True)
            self.logout_button.setEnabled(False)
    
    def on_login_failed(self, error_message):
        """处理登录失败事件"""
        self.is_logged_in = False
        self.login_button.setEnabled(True)
        
        # 检查是否需要重试登录
        # 只有在超时或网络错误的情况下才重试，并且未达到最大重试次数
        should_retry = False
        timeout_keywords = ['timeout', '超时', '连接超时', '响应超时', '网络错误', '网络连接']
        
        if any(keyword in error_message.lower() for keyword in timeout_keywords) and self.current_retry_count < self.max_retry_count:
            should_retry = True
            self.current_retry_count += 1
            retry_msg = f"登录超时，将在{self.retry_interval/1000}秒后进行第{self.current_retry_count}次重试..."
            self.logger.warning(f"{retry_msg} 原错误: {error_message}")
            
            # 不弹出错误对话框，而是显示重试信息
            self.update_status(retry_msg)
            
            # 使用定时器延迟执行重试
            QTimer.singleShot(self.retry_interval, self._retry_login)
        else:
            # 重置重试计数器
            self.current_retry_count = 0
            
            # 显示错误消息
            QMessageBox.critical(self, "登录失败", error_message)
            
            # 发送登录完成信号
            self.login_completed.emit(False, error_message)
            
            # 发送状态更新信号
            self.status_updated.emit(f"登录失败: {error_message}")
            
            self.logger.error(f"用户登录失败: {error_message}")
            
    def _retry_login(self):
        """执行登录重试"""
        if self.current_retry_count > 0:
            self.update_status(f"正在进行第{self.current_retry_count}次登录重试...")
            self.logger.info(f"执行第{self.current_retry_count}次登录重试")
            self.on_login_clicked()
    
    def on_login_clicked(self):
        """处理登录按钮点击事件"""
        # 点击登录按钮时，如果不是重试，则重置重试计数器
        if not self.current_retry_count > 0:
            self.current_retry_count = 0
        
        username = self.username_input.text().strip()
        password = self.password_input.text().strip()
        verify_code = self.verify_input.text().strip()
        
        # 验证输入
        if not username or not password:
            QMessageBox.warning(self, "输入错误", "请输入用户名和密码")
            return
        
        # 验证验证码输入
        if not verify_code:
            QMessageBox.warning(self, "输入错误", "请输入验证码")
            return
        
        # 保存登录凭据
        self.save_credentials()
        
        # 禁用登录按钮，防止重复点击
        self.login_button.setEnabled(False)
        
        try:
            # 确保使用正确的API配置
            api_config = getattr(self, 'api_config', {})
            if not api_config.get('api_base_url'):
                api_config['api_base_url'] = 'https://oz.wayrine.cn'
            
            # 创建并启动Playwright登录线程
            self.login_thread = LoginThread(
                username=username,
                password=password,
                headless=self.config.get('headless_mode', False),
                browser_type='edge'
            )
            
            # 设置验证码到登录线程（无头模式使用）
            if self.config.get('headless_mode', False):
                self.login_thread.captcha_code = verify_code
            
            # 连接信号
            self.login_thread.login_success.connect(self.on_login_success)
            self.login_thread.login_failed.connect(self.on_login_failed)
            self.login_thread.login_status.connect(self.update_status)
            
            # 启动线程
            self.login_thread.start()
        except Exception as e:
            error_msg = f"启动登录线程时发生错误: {str(e)}"
            self.logger.error(error_msg)
            self.log(error_msg)
            QMessageBox.critical(self, "错误", error_msg)
            self.login_button.setEnabled(True)
    
    def on_browser_closed(self):
        """处理浏览器关闭事件"""
        logger.info("检测到浏览器已关闭，正在更新登录状态...")
        
        # 如果当前处于登录状态，则更新为未登录
        if self.is_logged_in:
            self.is_logged_in = False
            
            # 更新UI元素状态
            if self.login_button and self.logout_button:
                self.login_button.setEnabled(True)
                self.logout_button.setEnabled(False)
            
            # 发送状态更新信号
            self.status_updated.emit("浏览器已关闭，登录已失效")
            
            # 更新模块管理器中的共享资源
            if hasattr(self.main_window, 'module_manager'):
                self.main_window.module_manager.update_shared_resource('browser', None)
                self.main_window.module_manager.update_shared_resource('login_state', False)
                self.main_window.module_manager.update_shared_resource('cookies', None)
            
            # 发送模块间通信信号 - 浏览器关闭事件
            self.publish_event(self.event_types['BROWSER_CLOSED'], {
                'source': 'login_module',
                'timestamp': datetime.now().isoformat()
            })
            
            logger.info("登录状态已更新为未登录")
            
    def on_logout_clicked(self):
        """处理退出登录按钮点击事件"""
        try:
            # 清理登录线程资源
            if hasattr(self, 'login_thread') and self.login_thread:
                try:
                    # 如果是旧的浏览器登录线程，仍然需要清理资源
                    if hasattr(self.login_thread, '_cleanup_edge_processes'):
                        self.login_thread._cleanup_edge_processes()
                    logger.info("已清理登录线程资源")
                except Exception as e:
                    logger.error(f"清理登录线程资源时出错: {str(e)}")
            
            # 更新模块管理器中的共享资源 - 清除认证信息
            if hasattr(self.main_window, 'module_manager'):
                # 清除浏览器相关资源
                self.main_window.module_manager.update_shared_resource('browser', None)
                self.main_window.module_manager.update_shared_resource('cookies', None)
                self.main_window.module_manager.update_shared_resource('login_state', False)
            
            # 清除本地凭据缓存
            if hasattr(self, 'load_auth_info') and hasattr(self, 'save_auth_info'):
                try:
                    # 清除本地保存的认证信息
                    self.save_auth_info(None, None, None)
                    logger.info("本地认证凭据已清理")
                except Exception as e:
                    logger.error(f"清理本地认证凭据时出错: {str(e)}")
            
            # 更新登录状态和UI
            self.is_logged_in = False
            self.login_button.setEnabled(True)
            self.logout_button.setEnabled(False)
            
            # 发送登录完成信号
            self.login_completed.emit(False, "已退出登录")
            
            # 发送状态更新信号
            self.status_updated.emit("已退出登录")
            
            # 发送模块间通信信号 - 登录状态变更
            self.publish_event(self.event_types['LOGIN_STATUS_CHANGED'], {
                'login_state': False,
                'message': '用户已退出登录',
                'timestamp': datetime.now().isoformat()
            })
            
            logger.info("用户已退出登录")
        except Exception as e:
            error_msg = f"退出登录时发生错误: {str(e)}"
            logger.error(error_msg)
            # 即使出错也设置为未登录状态
            self.is_logged_in = False
            self.login_button.setEnabled(True)
            self.logout_button.setEnabled(False)
            self.status_updated.emit(error_msg)
    
    def update_status(self, status):
        """更新状态标签"""
        if hasattr(self, 'status_label'):
            self.status_label.setText(status)
        
        # 使用线程安全的状态信号
        if hasattr(self, 'status_signal'):
            self.status_signal.emit(status)
    
    def is_authenticated(self):
        """检查用户是否已认证 - 优先基于Cookie验证"""
        # 基础检查：首先检查本地登录状态标志
        if not self.is_logged_in:
            return False
        
        # 增强检查：优先考虑基于cookie的登录状态
        try:
            # 优先检查模块管理器中的登录状态和认证信息
            if hasattr(self.main_window, 'module_manager'):
                # 获取模块管理器中的登录状态、认证令牌和cookies
                module_login_state = self.main_window.module_manager.get_shared_resource('login_state')
                auth_token = self.main_window.module_manager.get_shared_resource('auth_token')
                cookies = self.main_window.module_manager.get_shared_resource('cookies')
                
                # 1. 首先检查是否有有效的登录状态，无论是否有token
                if module_login_state:
                    # 1.1 如果有cookies，认为登录有效
                    if cookies and isinstance(cookies, list) and len(cookies) > 0:
                        logger.info("基于共享Cookie确认已认证")
                        return True
                    
                    # 1.2 有token的情况作为备选
                    if auth_token and auth_token.strip() and not auth_token.startswith('temp_'):
                        logger.info("基于有效Token确认已认证")
                        return True
                    
                    # 1.3 有登录状态但没有cookie和有效token，我们仍然认为登录有效
                    # 这是因为在某些情况下，浏览器会话可能独立于共享资源维持
                    logger.info("基于登录状态标志确认已认证")
                    return True
            

            
            # 3. 即使上述检查失败，仍然认为登录有效
            # 这是因为在我们的实现中，登录状态主要由Cookie维护，而非Token
            logger.info("登录状态检查完成，维持登录状态")
            
            # 在这种情况下，仍然返回本地登录状态标志，提供更好的容错性
            return self.is_logged_in
        except Exception as e:
            logger.error(f"执行登录状态检查时发生异常: {str(e)}")
            # 发生异常时，保守返回本地登录状态标志
            return self.is_logged_in
    
    def reset_login_state(self):
        """重置登录状态，用于登录超时后重新登录"""
        logger.info("重置登录状态，准备重新登录")
        
        # 停止任何可能在运行的登录线程
        if hasattr(self, 'login_thread') and self.login_thread and self.login_thread.isRunning():
            try:
                self.login_thread.stop()
                self.login_thread.wait(timeout=3000)
            except Exception as e:
                logger.error(f"停止登录线程时出错: {str(e)}")
        
        # 清理浏览器相关资源（向后兼容）
        if hasattr(self, '_cleanup_edge_processes'):
            try:
                self._cleanup_edge_processes()
            except Exception as e:
                logger.error(f"清理Edge进程时出错: {str(e)}")
        
        # 重置登录状态标志
        self.is_logged_in = False
        if hasattr(self.main_window, 'module_manager'):
            # 更新登录状态
            self.main_window.module_manager.update_shared_resource('login_state', False)
            
            # 清除浏览器相关资源
            self.main_window.module_manager.update_shared_resource('cookies', None)
            if 'user_data_dir' in self.main_window.module_manager.shared_resources:
                self.main_window.module_manager.update_shared_resource('user_data_dir', None)
        
        # 更新UI元素状态
        if self.login_button and self.logout_button:
            self.login_button.setEnabled(True)
            self.logout_button.setEnabled(False)
    
    def restart_login(self):
        """重启登录流程，用于登录超时后重新登录"""
        # 重置登录状态
        self.reset_login_state()
        
        # 自动触发登录
        logger.info("触发自动重新登录流程")
        self.on_login_clicked()
    
    def close(self):
        """关闭模块，释放资源"""
        # 停止登录线程（如果正在运行）
        if hasattr(self, 'login_thread') and self.login_thread and self.login_thread.isRunning():
            try:
                self.login_thread.stop()
                self.login_thread.wait(timeout=5000)  # 设置超时，避免死锁
            except Exception as e:
                logger.error(f"停止登录线程时出错: {str(e)}")
        
        # 清理浏览器相关资源（向后兼容）
        try:
            browser_pool = BrowserPoolManager.get_instance()
            browser_pool.close_all()
        except Exception as e:
            logger.error(f"关闭浏览器池时出错: {str(e)}")
            
        # 重置登录状态
        self.is_logged_in = False
        if hasattr(self.main_window, 'module_manager'):
            self.main_window.module_manager.update_shared_resource('login_state', False)
        self.login_button.setEnabled(True)
        self.logout_button.setEnabled(False)
            
    def stop_task(self):
        """停止任务，与基类保持一致的接口"""
        self.close()
            
    def get_module_name(self):
        """获取模块名称"""
        return "登录模块"

    def close_browser(self):
        """为主窗口关闭流程提供的兼容接口，委托到close()"""
        try:
            self.close()
        except Exception as e:
            self.logger.error(f"close_browser 执行失败: {str(e)}")

# 测试代码
if __name__ == "__main__":
    from PyQt5.QtWidgets import QApplication, QMainWindow
    import sys
    
    # 创建应用程序实例
    app = QApplication(sys.argv)
    
    # 创建一个简单的主窗口作为测试
    class TestMainWindow(QMainWindow):
        def __init__(self):
            super().__init__()
            # 创建一个模拟的模块管理器
            self.module_manager = type('ModuleManager', (object,), {
                'shared_resources': {},
                'register_module': lambda self, name, module: None,
                'update_shared_resource': lambda self, key, value: setattr(self, key, value) or self.shared_resources.update({key: value}),
                'get_shared_resource': lambda self, key: self.shared_resources.get(key)
            })()
        
        def log(self, message):
            print(f"[LOG] {message}")
            
        def set_status(self, status):
            print(f"[STATUS] {status}")
            
        def set_progress(self, progress):
            print(f"[PROGRESS] {progress}%")
    
    # 创建主窗口实例
    main_window = TestMainWindow()
    
    # 创建默认配置
    default_config = {
        'headless_mode': False,
        'remote_debugging_port': 9222
    }
    
    # 创建登录模块
    login_module = LoginModule(main_window, default_config)
    login_module.show()
    
    # 运行应用程序
    sys.exit(app.exec_())