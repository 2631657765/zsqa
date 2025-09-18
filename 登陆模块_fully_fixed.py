import os
import json
import time
import random
import shutil
import logging
import socket
from datetime import datetime
from PyQt5.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton, QLabel, QCheckBox, QMessageBox, QComboBox, QGroupBox, QFormLayout
from PyQt5.QtCore import Qt, pyqtSignal, QThread
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, InvalidSessionIdException, WebDriverException

class LoginModule(QWidget):
    login_success = pyqtSignal()
    login_failed = pyqtSignal(str)
    login_completed = pyqtSignal(bool)
    status_updated = pyqtSignal(str)
    browser_ready = pyqtSignal(object)
    
    # 添加新的信号用于线程间通信
    check_status_requested = pyqtSignal()
    login_status_checked = pyqtSignal(bool)
    
    # 添加配置变更信号
    config_changed = pyqtSignal(str, object)
    
    def __init__(self, main_window=None, config=None, login_url="https://oz.wayrine.cn/Login/index.html", cookies_path="login_cookies.json", config_path="login_config.json"):
        """初始化登录模块"""
        super().__init__()
        self.main_window = main_window
        self.config = config or {}
        self.login_url = login_url
        self.cookies_path = cookies_path
        self.config_path = config_path
        self.browser = None
        # 创建唯一的临时配置目录，避免多个实例冲突
        self.temp_profile_dir = f"temp_browser_profile_{int(time.time())}_{random.randint(1000, 9999)}"
        self.remote_debugging_port = 9222
        self.is_browser_active = False
        self.browser_process = None
        self.last_browser_check = 0
        self.check_interval = 5  # 浏览器状态检查间隔(秒)
        self.login_thread = None  # 登录线程
        self.debug_monitor_active = False  # 远程调试监控状态
        self.use_headless_mode = False  # 是否使用无头模式
        self.enable_remote_view = False  # 是否启用远程调试视图
        
        # 从全局配置管理器获取配置（如果主窗口有配置管理器）
        if self.main_window and hasattr(self.main_window, 'config_manager'):
            self.main_config = self.main_window.config_manager.get_module_config("LoginModule")
            # 连接配置变更信号
            self.config_changed.connect(self.main_window.config_manager.on_module_config_changed)
        else:
            self.main_config = self.config.copy()
        
        # 配置日志
        self.logger = logging.getLogger("LoginModule")
        self.logger.setLevel(logging.INFO)
        formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        
        # 控制台输出
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        self.logger.addHandler(console_handler)
        
        # 添加is_running属性，用于主界面判断模块运行状态
        self.is_running = False
        
        # 初始化UI
        self.init_ui()
        
        # 初始化浏览器
        self._init_browser()
        
        # 加载配置
        self.load_config()
        
        # 初始化浏览器
        self._init_browser()

    def get_module_name(self):
        """获取模块名称"""
        return "登录模块"
        
    def init_ui(self):
        """初始化UI界面"""
        self.setWindowTitle("登录模块")
        
        # 创建主布局
        main_layout = QVBoxLayout(self)
        
        # 创建登录配置区域
        config_group = QGroupBox("登录配置")
        config_layout = QFormLayout()
        
        # 用户名输入框
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("请输入用户名")
        self.username_edit.returnPressed.connect(self.on_return_pressed)
        # 连接文本变更信号，当用户修改时触发配置变更
        self.username_edit.textChanged.connect(lambda: self._on_config_field_changed("username", self.username_edit.text()))
        config_layout.addRow("用户名:", self.username_edit)
        
        # 密码输入框
        self.password_edit = QLineEdit()
        self.password_edit.setPlaceholderText("请输入密码")
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.returnPressed.connect(self.on_return_pressed)
        # 连接文本变更信号，当用户修改时触发配置变更
        self.password_edit.textChanged.connect(lambda: self._on_config_field_changed("password", self.password_edit.text()))
        config_layout.addRow("密码:", self.password_edit)
        
        # 浏览器启动位置选择
        self.browser_position_combo = QComboBox()
        self.browser_position_combo.addItems(["默认位置", "左上", "右上", "左下", "右下", "全屏"])
        # 连接选择变更信号，当用户修改时触发配置变更
        self.browser_position_combo.currentTextChanged.connect(lambda: self._on_config_field_changed("browser_position", self.browser_position_combo.currentText()))
        config_layout.addRow("浏览器位置:", self.browser_position_combo)
        
        # 自动登录选项
        self.auto_login_check = QCheckBox("启动时自动登录")
        # 连接状态变更信号，当用户修改时触发配置变更
        self.auto_login_check.stateChanged.connect(lambda: self._on_config_field_changed("auto_login", self.auto_login_check.isChecked()))
        config_layout.addRow(self.auto_login_check)
        
        # 记住密码选项
        self.remember_password_check = QCheckBox("记住密码")
        # 连接状态变更信号，当用户修改时触发配置变更
        self.remember_password_check.stateChanged.connect(lambda: self._on_config_field_changed("remember_password", self.remember_password_check.isChecked()))
        config_layout.addRow(self.remember_password_check)
        
        # 无头模式选项
        self.headless_mode_check = QCheckBox("使用无头模式")
        # 连接状态变更信号，当用户修改时触发配置变更
        self.headless_mode_check.stateChanged.connect(lambda: self._on_config_field_changed("use_headless_mode", self.headless_mode_check.isChecked()))
        config_layout.addRow(self.headless_mode_check)
        
        # 远程调试视图选项
        self.remote_view_check = QCheckBox("启用远程调试视图")
        # 连接状态变更信号，当用户修改时触发配置变更
        self.remote_view_check.stateChanged.connect(lambda: self._on_config_field_changed("enable_remote_view", self.remote_view_check.isChecked()))
        config_layout.addRow(self.remote_view_check)
        
        config_group.setLayout(config_layout)
        main_layout.addWidget(config_group)
        
        # 创建操作按钮区域
        button_layout = QHBoxLayout()
        
        # 自动登录按钮
        self.auto_login_button = QPushButton("自动登录")
        self.auto_login_button.clicked.connect(self.start_auto_login)
        button_layout.addWidget(self.auto_login_button)
        
        # 手动登录按钮
        self.manual_login_button = QPushButton("手动登录")
        self.manual_login_button.clicked.connect(self.start_manual_login)
        button_layout.addWidget(self.manual_login_button)
        
        # 关闭浏览器按钮
        self.close_browser_button = QPushButton("关闭浏览器")
        self.close_browser_button.clicked.connect(self.close_browser)
        button_layout.addWidget(self.close_browser_button)
        
        main_layout.addLayout(button_layout)
        
        # 创建信息显示区域
        self.status_label = QLabel("请点击登录按钮开始登录...")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet("color: blue;")
        main_layout.addWidget(self.status_label)
        
        # 提示信息
        tip_label = QLabel("提示: 可以使用鼠标点击登录按钮或按Enter键进行登录。")
        tip_label.setAlignment(Qt.AlignCenter)
        tip_label.setStyleSheet("color: red;")
        main_layout.addWidget(tip_label)
        
        self.setLayout(main_layout)
        
        # 加载配置
        self.load_config()
        
        # 设置信号与槽
        self.login_success.connect(self.on_login_success)
        self.login_failed.connect(self.on_login_failed)
        self.login_completed.connect(self.on_login_completed)
        self.status_updated.connect(self.on_status_updated)
        self.browser_ready.connect(self.on_browser_ready)
        
        # 如果主窗口有配置管理器，连接配置变更信号
        if self.main_window and hasattr(self.main_window, 'config_manager'):
            self.main_window.config_manager.config_changed.connect(self.on_config_changed)
    
    def on_return_pressed(self):
        """处理Enter键按下事件"""
        self.start_auto_login()
        
    def _on_config_field_changed(self, field_name, value):
        """当配置字段变更时的处理方法"""
        # 更新模块内部配置
        self.main_config[field_name] = value
        
        # 发送配置变更信号
        self.config_changed.emit(field_name, value)
        
        # 如果是一些关键配置变更，可能需要立即保存
        if field_name in ['use_headless_mode', 'enable_remote_view']:
            self.save_config()
            
    def on_config_changed(self, *args):
        """处理来自全局配置管理器的配置变更，兼容不同的参数格式"""
        # 尝试不同的参数格式
        if len(args) == 2:
            # 格式1: (field_name, value)
            field_name, value = args
            module_name = "unknown"
        elif len(args) == 3:
            # 格式2: (module_name, field_name, value)
            module_name, field_name, value = args
        else:
            # 不支持的参数格式
            return
            
        # 只有当变更来自其他模块或全局配置时，才更新UI
        if module_name != "LoginModule":
            if field_name == "remote_debugging_port" and hasattr(self, '_init_browser'):
                # 如果远程调试端口变更，可能需要重新初始化浏览器
                old_port = self.remote_debugging_port
                self.remote_debugging_port = value
                if self.is_browser_active and old_port != value:
                    self.logger.info(f"检测到远程调试端口变更，从 {old_port} 变更为 {value}")
                    # 可以选择提示用户重启浏览器或自动重启
            elif field_name == "use_headless_mode" and hasattr(self, 'headless_mode_check'):
                self.use_headless_mode = value
                self.headless_mode_check.setChecked(value)
            elif field_name == "is_headless_mode":
                # 这是一个状态变更，不是配置变更
                pass
            # 可以根据需要添加更多字段的处理
        
    def load_config(self):
        """加载配置文件"""
        try:
            # 优先从全局配置管理器加载配置
            if self.main_window and hasattr(self.main_window, 'config_manager'):
                module_config = self.main_window.config_manager.get_module_config("LoginModule")
                if module_config:
                    if 'remote_debugging_port' in module_config:
                        self.remote_debugging_port = module_config['remote_debugging_port']
                    
                    # 加载用户配置
                    if hasattr(self, 'username_edit') and 'username' in module_config:
                        self.username_edit.setText(module_config['username'])
                    if hasattr(self, 'password_edit') and 'password' in module_config:
                        self.password_edit.setText(module_config['password'])
                    if hasattr(self, 'browser_position_combo') and 'browser_position' in module_config:
                        index = self.browser_position_combo.findText(module_config['browser_position'])
                        if index >= 0:
                            self.browser_position_combo.setCurrentIndex(index)
                    if hasattr(self, 'auto_login_check') and 'auto_login' in module_config:
                        self.auto_login_check.setChecked(module_config['auto_login'])
                    if hasattr(self, 'remember_password_check') and 'remember_password' in module_config:
                        self.remember_password_check.setChecked(module_config['remember_password'])
                    
                    # 加载无头模式和远程调试视图配置
                    if hasattr(self, 'headless_mode_check') and 'use_headless_mode' in module_config:
                        self.headless_mode_check.setChecked(module_config['use_headless_mode'])
                        self.use_headless_mode = module_config['use_headless_mode']
                    if hasattr(self, 'remote_view_check') and 'enable_remote_view' in module_config:
                        self.remote_view_check.setChecked(module_config['enable_remote_view'])
                        self.enable_remote_view = module_config['enable_remote_view']
                    
                    self.logger.info(f"从全局配置管理器加载配置成功")
                    return
                
            # 如果全局配置管理器中没有配置，尝试从本地文件加载
            if os.path.exists(self.config_path):
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    # 加载配置的代码与原来相同
                    if 'remote_debugging_port' in config:
                        self.remote_debugging_port = config['remote_debugging_port']
                    
                    # 加载用户配置
                    if hasattr(self, 'username_edit') and 'username' in config:
                        self.username_edit.setText(config['username'])
                    if hasattr(self, 'password_edit') and 'password' in config:
                        self.password_edit.setText(config['password'])
                    if hasattr(self, 'browser_position_combo') and 'browser_position' in config:
                        index = self.browser_position_combo.findText(config['browser_position'])
                        if index >= 0:
                            self.browser_position_combo.setCurrentIndex(index)
                    if hasattr(self, 'auto_login_check') and 'auto_login' in config:
                        self.auto_login_check.setChecked(config['auto_login'])
                    if hasattr(self, 'remember_password_check') and 'remember_password' in config:
                        self.remember_password_check.setChecked(config['remember_password'])
                    
                    # 加载无头模式和远程调试视图配置
                    if hasattr(self, 'headless_mode_check') and 'use_headless_mode' in config:
                        self.headless_mode_check.setChecked(config['use_headless_mode'])
                        self.use_headless_mode = config['use_headless_mode']
                    if hasattr(self, 'remote_view_check') and 'enable_remote_view' in config:
                        self.remote_view_check.setChecked(config['enable_remote_view'])
                        self.enable_remote_view = config['enable_remote_view']
                    
                    self.logger.info(f"配置文件加载成功: {self.config_path}")
                    # 如果有全局配置管理器，将本地配置同步到全局配置
                    if self.main_window and hasattr(self.main_window, 'config_manager'):
                        self.main_window.config_manager.set_module_config("LoginModule", config)
        except Exception as e:
            self.logger.warning(f"加载配置文件失败，使用默认配置: {str(e)}")

    def save_config(self):
        """保存配置文件"""
        try:
            config = {
                'remote_debugging_port': self.remote_debugging_port,
                'last_used': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            }
            
            # 保存用户配置
            if hasattr(self, 'username_edit'):
                config['username'] = self.username_edit.text()
            if hasattr(self, 'password_edit') and hasattr(self, 'remember_password_check') and self.remember_password_check.isChecked():
                config['password'] = self.password_edit.text()
            else:
                config['password'] = ''
            if hasattr(self, 'browser_position_combo'):
                config['browser_position'] = self.browser_position_combo.currentText()
            if hasattr(self, 'auto_login_check'):
                config['auto_login'] = self.auto_login_check.isChecked()
            if hasattr(self, 'remember_password_check'):
                config['remember_password'] = self.remember_password_check.isChecked()
            
            # 保存无头模式和远程调试视图配置
            if hasattr(self, 'headless_mode_check'):
                config['use_headless_mode'] = self.headless_mode_check.isChecked()
                self.use_headless_mode = self.headless_mode_check.isChecked()
            if hasattr(self, 'remote_view_check'):
                config['enable_remote_view'] = self.remote_view_check.isChecked()
                self.enable_remote_view = self.remote_view_check.isChecked()
            
            # 优先使用全局配置管理器保存配置
            if self.main_window and hasattr(self.main_window, 'config_manager'):
                self.main_window.config_manager.set_module_config("LoginModule", config)
                self.logger.info(f"配置已保存至全局配置管理器")
            else:
                # 否则保存到本地文件
                with open(self.config_path, 'w', encoding='utf-8') as f:
                    json.dump(config, f, ensure_ascii=False, indent=2)
                self.logger.info(f"配置已保存至 {self.config_path}")
                
            # 发送配置变更信号
            for key, value in config.items():
                self.config_changed.emit(key, value)
        except Exception as e:
            self.logger.error(f"保存配置失败: {str(e)}")

    def _init_browser(self):
        """初始化浏览器配置"""
        # 清理临时文件
        self._cleanup_temp_files()
        
        try:
            # 检查远程调试端口是否被占用
            if self._is_port_in_use(self.remote_debugging_port):
                self.logger.warning(f"端口 {self.remote_debugging_port} 已被占用，尝试使用其他端口")
                self.remote_debugging_port = self._find_available_port()
                self.logger.info(f"使用新端口: {self.remote_debugging_port}")
                # 保存新端口配置
                self.save_config()
                # 通过配置变更信号通知其他模块
            
            # 清理旧的临时目录
            if os.path.exists(self.temp_profile_dir):
                shutil.rmtree(self.temp_profile_dir, ignore_errors=True)
                self.logger.info(f"已清理旧的临时配置目录: {self.temp_profile_dir}")
            
            # 配置Edge浏览器选项
            options = webdriver.EdgeOptions()
            
            # 优先使用配置中的Edge驱动程序路径
            driver_path = None
            if hasattr(self, 'main_config') and 'driver_path' in self.main_config:
                driver_path = self.main_config['driver_path']
                self.logger.info(f"从配置中获取Edge驱动程序路径: {driver_path}")
            
            # 如果配置中没有指定或指定的路径不存在，则使用默认本地路径
            if not driver_path or not os.path.exists(driver_path):
                driver_path = os.path.join(os.path.dirname(__file__), 'EdgeDriver', 'msedgedriver.exe')
                self.logger.info(f"使用默认本地Edge驱动程序: {driver_path}")
            
            if os.path.exists(driver_path):
                self.logger.info(f"使用Edge驱动程序: {driver_path}")
            else:
                self.logger.warning(f"未找到Edge驱动程序: {driver_path}")
            
            # 禁用自动化控制特征
            options.add_experimental_option("excludeSwitches", ["enable-automation"])
            options.add_experimental_option("useAutomationExtension", False)
            
            # 优化性能和规避检测
            options.add_argument("--disable-blink-features=AutomationControlled")
            options.add_argument("--no-sandbox")
            options.add_argument("--disable-dev-shm-usage")
            
            # 使用更稳定的无头模式配置，避免GPU相关问题
            options.add_argument("--disable-gpu")
            options.add_argument("--disable-software-rasterizer")
            options.add_argument("--disable-extensions")
            options.add_argument("--disable-notifications")
            
            # 设置用户数据目录
            options.add_argument(f"user-data-dir={self.temp_profile_dir}")
            
            # 根据设置决定是否使用无头模式
            headless_enabled = hasattr(self, 'headless_mode_check') and self.headless_mode_check.isChecked()
            if headless_enabled:
                self.logger.info("启用无头模式")
                # 使用更稳定的无头模式参数
                options.add_argument("--headless=new")  # 使用新版无头模式
                options.add_argument("--window-size=1920,1080")
                # 启用远程调试功能，方便在无头模式下查看浏览器状态
                options.add_argument("--remote-debugging-pipe")  # 使用管道进行远程调试
            else:
                options.add_argument("--start-maximized")  # 非无头模式下最大化窗口
            
            # 随机用户代理
            user_agents = [
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Edge/114.0.1823.67"
            ]
            options.add_argument(f"user-agent={random.choice(user_agents)}")
            
            # 始终启用远程调试，无论是无头模式还是正常模式
            options.add_argument(f"--remote-debugging-port={self.remote_debugging_port}")
            options.add_argument("--remote-debugging-address=localhost")  # 使用localhost更安全
            
            # 增加浏览器稳定性的配置
            options.add_argument("--disable-popup-blocking")
            options.add_argument("--disable-default-apps")
            options.add_argument("--disable-features=VizDisplayCompositor")
            
            # 配置服务选项以增加稳定性
            from selenium.webdriver.edge.service import Service
            service = Service(driver_path) if os.path.exists(driver_path) else Service()
            service.creationflags = 0  # 不使用任何特殊标志
            
            # 初始化浏览器
            self.browser = webdriver.Edge(options=options, service=service)
            self.is_browser_active = True
            self.last_browser_check = time.time()
            
            # 进一步规避检测
            self.browser.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            
            self.logger.info("浏览器初始化成功")
            
            # 构建远程调试URL
            remote_debug_url = f"http://localhost:{self.remote_debugging_port}"
            self.logger.info(f"远程调试地址: {remote_debug_url}")
            
            # 检查是否启用了无头模式
            headless_enabled = hasattr(self, 'headless_mode_check') and self.headless_mode_check.isChecked()
            
            self.logger.debug(f"无头模式状态: {headless_enabled}, 远程调试端口: {self.remote_debugging_port}")
            
            # 如果启用了无头模式，记录远程调试信息
            if headless_enabled:
                    try:
                        # 发送状态更新信号
                        self.status_updated.emit(f"无头模式已启用，远程调试地址: {remote_debug_url}")
                        self.logger.info(f"无头模式已启用，远程调试地址: {remote_debug_url}")
                        
                        # 通知主窗口更新共享资源，让远程视图模块可以检测到
                        if self.main_window and hasattr(self.main_window, 'module_manager'):
                            self.main_window.module_manager.update_shared_resource("remote_debugging_port", self.remote_debugging_port)
                            self.main_window.module_manager.update_shared_resource("is_headless_mode", headless_enabled)
                            
                        # 发送配置变更信号
                        self.config_changed.emit("remote_debugging_port", self.remote_debugging_port)
                        self.config_changed.emit("use_headless_mode", headless_enabled)
                        self.config_changed.emit("is_headless_mode", headless_enabled)
                        
                    except Exception as e:
                        self.logger.error(f"设置远程调试信息时出错: {str(e)}")
                        self.status_updated.emit(f"远程调试配置已完成，但通知远程视图模块失败")
            
            # 检查浏览器是否正常运行
            if self._is_browser_responsive():
                self.logger.info("浏览器已准备就绪")
                self.browser_ready.emit(self.browser)
                # 设置浏览器窗口位置
                self._set_browser_position()
            else:
                self.logger.error("浏览器无响应")
                self.browser = None
                self.is_browser_active = False
                
        except Exception as e:
            self.logger.error(f"浏览器初始化失败: {str(e)}")
            self.browser = None
            self.is_browser_active = False
            # 记录详细错误日志到文件
            self._log_error_details("初始化浏览器", str(e))
            # 尝试使用备用方法初始化浏览器
            self._init_browser_fallback()

    def _init_browser_fallback(self):
        """备用浏览器初始化方法"""
        try:
            self.logger.info("尝试使用备用方法初始化浏览器...")
            
            # 使用更简单的浏览器配置
            options = webdriver.EdgeOptions()
            options.add_argument("--no-sandbox")
            options.add_argument("--disable-dev-shm-usage")
            options.add_argument("--start-maximized")
            
            # 优先使用配置中的Edge驱动程序路径
            driver_path = None
            if hasattr(self, 'main_config') and 'driver_path' in self.main_config:
                driver_path = self.main_config['driver_path']
                self.logger.info(f"从配置中获取Edge驱动程序路径: {driver_path}")
            
            # 如果配置中没有指定或指定的路径不存在，则使用默认本地路径
            if not driver_path or not os.path.exists(driver_path):
                driver_path = os.path.join(os.path.dirname(__file__), 'EdgeDriver', 'msedgedriver.exe')
                self.logger.info(f"使用默认本地Edge驱动程序: {driver_path}")
            
            # 使用本地驱动程序
            from selenium.webdriver.edge.service import Service
            service = Service(driver_path) if os.path.exists(driver_path) else Service()
            self.browser = webdriver.Edge(options=options, service=service)
            self.is_browser_active = True
            self.last_browser_check = time.time()
            
            self.logger.info("备用浏览器初始化成功")
            if self._is_browser_responsive():
                self.browser_ready.emit(self.browser)
                self._set_browser_position()
        except Exception as e:
            self.logger.error(f"备用浏览器初始化也失败: {str(e)}")
            self.browser = None
            self.is_browser_active = False
            self._log_error_details("备用浏览器初始化", str(e))
            
    def _cleanup_temp_files(self):
        """清理临时文件"""
        try:
            if os.path.exists(self.temp_profile_dir):
                # 先尝试正常删除
                try:
                    # 使用更安全的方式删除目录，设置ignore_errors=True避免权限问题导致的卡死
                    shutil.rmtree(self.temp_profile_dir, ignore_errors=True)
                    self.logger.info(f"已清理旧的临时配置目录: {self.temp_profile_dir}")
                except PermissionError:
                    # 如果遇到权限错误，记录日志但不阻塞程序
                    self.logger.warning(f"无法正常删除临时目录，权限被拒绝: {self.temp_profile_dir}")
                except Exception as inner_e:
                    self.logger.warning(f"清理临时目录时出错: {str(inner_e)}")
            
            # 清理其他可能的旧临时目录
            for item in os.listdir('.'):
                if item.startswith('temp_browser_profile_') and os.path.isdir(item):
                    try:
                        shutil.rmtree(item, ignore_errors=True)
                        self.logger.info(f"已清理残留的临时配置目录: {item}")
                    except Exception as cleanup_e:
                        self.logger.warning(f"清理残留临时目录 {item} 时出错: {str(cleanup_e)}")
        except Exception as e:
            self.logger.warning(f"清理临时文件时出错: {str(e)}")
            # 不抛出异常，避免影响程序正常退出
            pass
    
    def closeEvent(self, event):
        """窗口关闭事件处理"""
        self.logger.info("准备关闭登录模块...")
        
        # 设置模块运行状态为False
        self.is_running = False
        
        # 停止登录线程
        if hasattr(self, 'login_thread') and self.login_thread and self.login_thread.isRunning():
            self.logger.info("停止登录线程...")
            self.login_thread.stop()
            # 最多等待2秒让线程结束
            self.login_thread.wait(2000)
            self.logger.info("登录线程已停止")
        
        # 停止远程调试监控
        if hasattr(self, 'debug_monitor_active') and self.debug_monitor_active:
            self._stop_debug_port_monitor()
        
        # 清理临时文件（异步执行，避免阻塞），但保留浏览器实例供其他模块使用
        import threading
        cleanup_thread = threading.Thread(target=self._async_cleanup, daemon=True)
        cleanup_thread.start()
        
        # 立即接受关闭事件，不阻塞UI
        event.accept()
        self.logger.info("登录模块窗口已关闭")
        
    def _async_cleanup(self):
        """异步执行资源清理，避免阻塞主UI线程"""
        try:
            # 清理临时文件，但保留浏览器实例供其他模块使用
            self.logger.info("开始异步清理临时文件...")
            self._cleanup_temp_files()
            self.logger.info("资源清理完成")
        except Exception as e:
            self.logger.error(f"异步清理过程中出错: {str(e)}")
            
    def _is_browser_responsive(self):
        """检查浏览器是否响应"""
        try:
            if self.browser:
                # 尝试执行更可靠的检查
                self.browser.execute_script("return 1+1")  # 简单的JavaScript执行
                return True
            return False
        except (InvalidSessionIdException, WebDriverException, Exception):
            return False
        
    def _log_error_details(self, operation, error_message):
        """记录详细错误日志"""
        import traceback
        self.logger.error(f"{operation} 异常详情:")
        self.logger.error(traceback.format_exc())
        
        # 尝试将错误日志保存到文件
        try:
            error_log_path = "login_error.log"
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            with open(error_log_path, 'a', encoding='utf-8') as f:
                f.write(f"\n[{timestamp}] {operation} 异常:\n")
                f.write(f"错误信息: {error_message}\n")
                f.write(f"堆栈跟踪:\n{traceback.format_exc()}\n")
                f.write("="*80 + "\n")
        except Exception as log_error:
            self.logger.warning(f"保存错误日志到文件时出错: {str(log_error)}")
        
    def _check_browser_status(self):
        """检查浏览器状态"""
        # 基本检查
        if not self.browser or not self.is_browser_active:
            return False
        
        # 执行响应性检查
        return self._is_browser_responsive()
        
    def _perform_auto_login(self, username, password):
        """执行自动登录"""
        try:
            # 尝试加载Cookies
            if self.load_cookies() and self.check_login_status():
                self.logger.info("使用已保存的登录状态")
                return True
            
            # 执行登录操作
            return self.login(username, password)
        except Exception as e:
            self.logger.error(f"自动登录过程出错: {str(e)}")
            self._log_error_details("自动登录", str(e))
            return False

    def _perform_manual_login(self):
        """执行手动登录"""
        try:
            # 打开登录页面
            self.browser.get(self.login_url)
            self.logger.info("已打开登录页面，请手动登录")
            
            # 等待登录成功，设置较长的超时时间
            start_time = time.time()
            login_success = False
            
            while time.time() - start_time < 600:  # 10分钟超时
                self._human_delay(5, 10)  # 每5-10秒检查一次
                
                # 检查浏览器是否仍有效
                if not self._is_browser_valid():
                    self.logger.error("浏览器实例已失效，登录过程中断")
                    break
                
                # 检查是否登录成功
                if self.check_login_status():
                    login_success = True
                    break
                    
                # 显示剩余等待时间
                elapsed_time = time.time() - start_time
                remaining_time = 600 - elapsed_time
                self.logger.info(f"等待手动登录中... 剩余时间: {int(remaining_time/60)}分{int(remaining_time%60)}秒")
                self.status_updated.emit(f"等待手动登录中... 剩余时间: {int(remaining_time/60)}分{int(remaining_time%60)}秒")
            
            if login_success:
                self.logger.info("手动登录成功")
                # 尝试保存Cookies
                self.save_cookies()
                return True
            else:
                self.logger.error("手动登录超时或未成功")
                return False
        except Exception as e:
            self.logger.error(f"手动登录过程出错: {str(e)}")
            return False
    
    def start_auto_login(self):
        """启动自动登录，支持重试功能"""
        max_retries = 3
        retries = 0
        
        # 设置模块运行状态为True
        self.is_running = True
        
        while retries < max_retries:
            self.status_updated.emit(f"正在准备自动登录... (尝试 {retries+1}/{max_retries})")
            try:
                # 获取用户名和密码
                username = self.username_edit.text()
                password = self.password_edit.text()
                
                if not username or not password:
                    self.login_failed.emit("用户名和密码不能为空")
                    self.is_running = False
                    return
                
                # 保存配置
                self.save_config()
                
                # 检查浏览器状态
                if not self._check_browser_status():
                    self._init_browser()
                    
                if not self.browser:
                    self.login_failed.emit("浏览器初始化失败")
                    self.is_running = False
                    return
                
                # 执行自动登录
                login_success = self._perform_auto_login(username, password)
                
                if login_success:
                    self.login_success.emit()
                    self.is_running = False
                    return
                else:
                    retries += 1
                    if retries < max_retries:
                        # 显示重试对话框
                        reply = QMessageBox.question(self, "登录失败", 
                            f"自动登录失败，是否重试？ (剩余 {max_retries - retries} 次尝试)",
                            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
                        
                        if reply == QMessageBox.No:
                            self.login_failed.emit("自动登录失败，请尝试手动登录")
                            self.is_running = False
                            return
                        # 重试前等待一小段时间
                        self.status_updated.emit("准备重试自动登录...")
                        time.sleep(1)
                    else:
                        self.login_failed.emit("自动登录失败，请尝试手动登录")
                        self.is_running = False
                        return
                
            except Exception as e:
                retries += 1
                self.logger.error(f"自动登录异常: {str(e)}")
                
                if retries < max_retries:
                    # 显示重试对话框
                    reply = QMessageBox.question(self, "登录异常", 
                        f"自动登录发生异常: {str(e)}\n是否重试？ (剩余 {max_retries - retries} 次尝试)",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
                    
                    if reply == QMessageBox.No:
                            self.login_failed.emit(f"自动登录异常: {str(e)}")
                            # 记录详细错误日志到文件
                            self._log_error_details("自动登录", str(e))
                            self.is_running = False
                            return
                    # 重试前等待一小段时间
                    self.status_updated.emit("准备重试自动登录...")
                    time.sleep(1)
                else:
                    self.login_failed.emit(f"自动登录异常: {str(e)}")
                    # 记录详细错误日志到文件
                    self._log_error_details("自动登录", str(e))
                    self.is_running = False
                    return
            finally:
                self.login_completed.emit(True)
                # 确保在登录流程结束后设置运行状态为False
                self.is_running = False
            
    def start_manual_login(self):
        """启动手动登录，支持重试功能"""
        max_retries = 2
        retries = 0
        
        # 设置模块运行状态为True
        self.is_running = True
        
        while retries < max_retries:
            self.status_updated.emit(f"正在准备手动登录... (尝试 {retries+1}/{max_retries})")
            try:
                # 检查浏览器状态
                if not self._check_browser_status():
                    self._init_browser()
                    
                if not self.browser:
                    self.login_failed.emit("浏览器初始化失败")
                    self.is_running = False
                    return
                
                # 执行手动登录
                login_success = self._perform_manual_login()
                
                if login_success:
                    self.login_success.emit()
                    self.is_running = False
                    return
                else:
                    retries += 1
                    if retries < max_retries:
                        # 显示重试对话框
                        reply = QMessageBox.question(self, "登录失败", 
                            f"手动登录失败，是否重试？ (剩余 {max_retries - retries} 次尝试)",
                            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
                        
                        if reply == QMessageBox.No:
                            self.login_failed.emit("手动登录失败")
                            self.is_running = False
                            return
                        # 重试前等待一小段时间
                        self.status_updated.emit("准备重试手动登录...")
                        time.sleep(1)
                    else:
                        self.login_failed.emit("手动登录失败")
                        self.is_running = False
                        return
                
            except Exception as e:
                retries += 1
                self.logger.error(f"手动登录异常: {str(e)}")
                
                if retries < max_retries:
                    # 显示重试对话框
                    reply = QMessageBox.question(self, "登录异常", 
                        f"手动登录发生异常: {str(e)}\n是否重试？ (剩余 {max_retries - retries} 次尝试)",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
                    
                    if reply == QMessageBox.No:
                            self.login_failed.emit(f"手动登录异常: {str(e)}")
                            # 记录详细错误日志到文件
                            self._log_error_details("手动登录", str(e))
                            self.is_running = False
                            return
                    # 重试前等待一小段时间
                    self.status_updated.emit("准备重试手动登录...")
                    time.sleep(1)
                else:
                    self.login_failed.emit(f"手动登录异常: {str(e)}")
                    # 记录详细错误日志到文件
                    self._log_error_details("手动登录", str(e))
                    self.is_running = False
                    return
            finally:
                self.login_completed.emit(True)
                break
        
        # 如果所有尝试都失败
        self.login_completed.emit(True)

    def on_login_success(self):
        """登录成功处理"""
        self.logger.info("登录成功")
        self.status_updated.emit("登录成功！")
        self.status_label.setText("登录成功！")
        self.status_label.setStyleSheet("color: green;")
        
        # 从登录Session中提取Cookie，存入共享资源
        self.share_login_cookies()
        
        # 保存Cookies
        self.save_cookies()
        
        # 延迟关闭登录窗口，给用户时间看到登录成功信息
        import threading
        threading.Timer(2.0, self.close).start()
        
    def share_login_cookies(self):
        """从登录Session中提取Cookie，存入共享资源"""
        try:
            if not self._is_browser_valid():
                self.logger.error("浏览器实例无效，无法共享Cookie")
                return
                
            # 1. 从登录Session中提取Cookie
            login_cookies = []
            cookies = self.browser.get_cookies()
            
            for cookie in cookies:
                # 确保每个Cookie包含Playwright需要的关键字段
                cookie_info = {
                    "name": cookie.get('name', ''),
                    "value": cookie.get('value', ''),
                    "domain": cookie.get('domain', '.oz.wayrine.cn'),
                    "path": cookie.get('path', '/'),
                    "httpOnly": cookie.get('httpOnly', False),
                    "secure": cookie.get('secure', True)
                }
                login_cookies.append(cookie_info)
                
            # 2. 更新共享资源
            if self.main_window and hasattr(self.main_window, 'module_manager'):
                # 保留原有的键名，确保兼容性
                self.main_window.module_manager.update_shared_resource("browser", self.browser)
                self.main_window.module_manager.update_shared_resource("login_state", True)
                self.main_window.module_manager.update_shared_resource("cookies", login_cookies)
                
                # 同时添加新的键名，方便后续统一管理
                self.main_window.module_manager.update_shared_resource("shared_login_cookies", login_cookies)
                
                # 记录共享资源更新结果（细节日志）
                self.logger.debug(f"✅ 已更新共享资源 - browser: {'已设置' if self.browser else '未设置'}")
                self.logger.debug(f"✅ 已更新共享资源 - login_state: True")
                self.logger.debug(f"✅ 已更新共享资源 - cookies: {'已设置' if login_cookies else '未设置'} ({len(login_cookies)}条)")
                self.logger.debug(f"✅ 已更新共享资源 - shared_login_cookies: {'已设置' if login_cookies else '未设置'} ({len(login_cookies)}条)"),
                
                # 获取并记录更新后的共享资源状态，确保正确性
                updated_browser = self.main_window.module_manager.get_shared_resource("browser")
                updated_login_state = self.main_window.module_manager.get_shared_resource("login_state")
                updated_cookies = self.main_window.module_manager.get_shared_resource("cookies")
                updated_shared_cookies = self.main_window.module_manager.get_shared_resource("shared_login_cookies")
                
                self.logger.debug(f"🔍 验证共享资源 - browser: {'有效' if updated_browser else '无效'}")
                self.logger.debug(f"🔍 验证共享资源 - login_state: {updated_login_state}")
                self.logger.debug(f"🔍 验证共享资源 - cookies: {'有效' if updated_cookies and len(updated_cookies) > 0 else '无效'} ({len(updated_cookies) if updated_cookies else 0}条)")
                self.logger.debug(f"🔍 验证共享资源 - shared_login_cookies: {'有效' if updated_shared_cookies and len(updated_shared_cookies) > 0 else '无效'} ({len(updated_shared_cookies) if updated_shared_cookies else 0}条)"),
                
                # 如果更新后的Cookie数量不一致，记录警告
                if login_cookies and updated_cookies and len(login_cookies) != len(updated_cookies):
                    self.logger.warning(f"⚠️ 共享Cookie数量不一致: 原数量={len(login_cookies)}, 共享后={len(updated_cookies)}")
                if login_cookies and updated_shared_cookies and len(login_cookies) != len(updated_shared_cookies):
                    self.logger.warning(f"⚠️ shared_login_cookies数量不一致: 原数量={len(login_cookies)}, 共享后={len(updated_shared_cookies)}")
                
            # 3. 输出日志，确认共享结果（方便调试）
            self.logger.info(f"✅ 登录模块共享Cookie完成：共{len(login_cookies)}条")
            for i, cookie in enumerate(login_cookies[:3]):  # 只打印前3条，避免日志过长
                self.logger.info(f"  Cookie{i+1}：name={cookie['name']}, domain={cookie['domain']}")
                
            return login_cookies
        except Exception as e:
            self.logger.error(f"共享Cookie失败：{str(e)}")
            import traceback
            self.logger.error(traceback.format_exc())
            return []
        
    def on_login_failed(self, error_message):
        """登录失败处理"""
        self.logger.error(f"登录失败: {error_message}")
        self.status_updated.emit(f"登录失败: {error_message}")
        self.status_label.setText(f"登录失败: {error_message}")
        self.status_label.setStyleSheet("color: red;")
        
        # 显示错误消息框
        QMessageBox.critical(self, "登录失败", error_message)
        
    def on_login_completed(self, success):
        """登录完成处理"""
        self.logger.info(f"登录过程已完成，成功状态: {success}")
        
    def on_status_updated(self, status_message):
        """状态更新处理"""
        self.status_label.setText(status_message)
        # 通知主界面更新状态栏
        if self.main_window:
            self.main_window.set_status(f"登录模块: {status_message}")
        
    def on_browser_ready(self, browser):
        """浏览器就绪处理"""
        self.logger.info("浏览器已准备就绪")
        
    def on_shared_resource_updated(self, key, value):
        """共享资源更新处理"""
        if key == "remote_view_request" and value == "refresh_browser":
            # 远程视图模块请求刷新浏览器状态
            if self.browser and self._is_browser_valid():
                try:
                    # 执行一个简单的JS来刷新页面状态
                    self.browser.execute_script("console.log('Remote view refresh request received');")
                    self.logger.info("已响应远程视图模块的刷新请求")
                except Exception as e:
                    self.logger.error(f"响应远程视图模块刷新请求失败: {str(e)}")
            
        # 其他共享资源更新处理
        pass
        
    def close_browser(self):
        """关闭浏览器"""
        self.status_updated.emit("正在关闭浏览器...")
        try:
            if self.browser:
                # 尝试优雅地关闭浏览器
                self.browser.quit()
                self.logger.info("浏览器已成功关闭")
            self.browser = None
            self.is_browser_active = False
            
            # 清理临时文件
            self._cleanup_temp_files()
            
            self.status_updated.emit("浏览器已关闭")
        except Exception as e:
            self.logger.error(f"关闭浏览器时出错: {str(e)}")
            self.status_updated.emit(f"关闭浏览器时出错: {str(e)}")
            
    def _set_browser_position(self):
        """设置浏览器窗口位置"""
        try:
            if not self.browser or not self._is_browser_valid():
                return
            
            # 获取用户选择的位置
            position = self.browser_position_combo.currentText()
            
            # 获取屏幕尺寸
            screen_width = 1920  # 默认值，实际应用中可以通过PyQt5获取
            screen_height = 1080
            
            # 浏览器窗口尺寸
            window_width = 1200
            window_height = 800
            
            # 设置窗口位置
            if position == "左上":
                self.browser.set_window_position(0, 0)
                self.browser.set_window_size(window_width, window_height)
            elif position == "右上":
                self.browser.set_window_position(screen_width - window_width, 0)
                self.browser.set_window_size(window_width, window_height)
            elif position == "左下":
                self.browser.set_window_position(0, screen_height - window_height)
                self.browser.set_window_size(window_width, window_height)
            elif position == "右下":
                self.browser.set_window_position(screen_width - window_width, screen_height - window_height)
                self.browser.set_window_size(window_width, window_height)
            elif position == "全屏":
                self.browser.maximize_window()
            else:  # 默认位置
                # 居中显示
                x = (screen_width - window_width) // 2
                y = (screen_height - window_height) // 2
                self.browser.set_window_position(x, y)
                self.browser.set_window_size(window_width, window_height)
                
        except Exception as e:
            self.logger.warning(f"设置浏览器位置失败: {str(e)}")
    
    def _save_cookies(self):
        """保存登录Cookies"""
        try:
            if not self._is_browser_valid():
                self.logger.error("浏览器实例无效，无法保存Cookies")
                return False
            
            cookies = self.browser.get_cookies()
            with open(self.cookies_path, 'w', encoding='utf-8') as f:
                json.dump(cookies, f, ensure_ascii=False, indent=2)
            self.logger.info(f"登录Cookies已保存至 {self.cookies_path}")
            return True
        except Exception as e:
            self.logger.error(f"保存Cookies失败: {str(e)}")
            # 打印详细错误信息，方便调试
            import traceback
            self.logger.error(traceback.format_exc())
            return False

    def _human_delay(self, min_sec=0.5, max_sec=1.5):
        """模拟人类操作延迟"""
        time.sleep(random.uniform(min_sec, max_sec))

    def _get_element_with_retry(self, by, value, max_retry=3, timeout=10):
        """带重试机制的元素定位"""
        for i in range(max_retry):
            try:
                if not self._is_browser_valid():
                    raise Exception("浏览器实例无效")
                return WebDriverWait(self.browser, timeout).until(
                    EC.presence_of_element_located((by, value))
                )
            except (TimeoutException, NoSuchElementException):
                if i == max_retry - 1:
                    raise
                self.logger.warning(f"第{i+1}次尝试定位元素失败，重试中...")
                self._human_delay(1, 2)

    def _is_port_in_use(self, port):
        """检查端口是否被占用"""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                return s.connect_ex(('localhost', port)) == 0
        except:
            return False
            
    def _find_available_port(self):
        """查找可用端口"""
        for port in range(9223, 9300):
            if not self._is_port_in_use(port):
                return port
        return 9222

    def _is_browser_valid(self):
        """检查浏览器实例是否有效"""
        # 定期检查浏览器状态，避免频繁检查影响性能
        current_time = time.time()
        if current_time - self.last_browser_check > self.check_interval:
            self.last_browser_check = current_time
            
            # 基本检查
            if not self.browser or not self.is_browser_active:
                return False
            
            try:
                # 尝试获取当前URL来验证浏览器是否有效
                self.browser.current_url
                return True
            except (InvalidSessionIdException, WebDriverException, Exception):
                self.is_browser_active = False
                return False
        
        # 在检查间隔内，直接返回缓存的状态
        return self.is_browser_active

    def save_cookies(self):
        """保存登录状态Cookies"""
        try:
            if not self._is_browser_valid():
                self.logger.error("浏览器实例无效，无法保存Cookies")
                return False
            
            cookies = self.browser.get_cookies()
            with open(self.cookies_path, 'w', encoding='utf-8') as f:
                json.dump(cookies, f, ensure_ascii=False, indent=2)
            self.logger.info(f"登录Cookies已保存至 {self.cookies_path}")
            return True
        except Exception as e:
            self.logger.error(f"保存Cookies失败: {str(e)}")
            # 打印详细错误信息，方便调试
            import traceback
            self.logger.error(traceback.format_exc())
            return False

    def load_cookies(self):
        """加载已保存的Cookies"""
        if not os.path.exists(self.cookies_path):
            self.logger.warning("未找到保存的Cookies文件")
            return False
            
        try:
            if not self._is_browser_valid():
                self.logger.error("浏览器实例无效，无法加载Cookies")
                # 尝试重新初始化浏览器
                self.logger.info("尝试重新初始化浏览器...")
                self._init_browser()
                if not self._is_browser_valid():
                    return False
            
            self.browser.get(self.login_url)
            self._human_delay(1, 2)
            
            with open(self.cookies_path, 'r', encoding='utf-8') as f:
                cookies = json.load(f)
                
            for cookie in cookies:
                # 处理可能的过期Cookie
                if 'expiry' in cookie:
                    del cookie['expiry']
                try:
                    self.browser.add_cookie(cookie)
                except Exception as e:
                    self.logger.warning(f"添加Cookie失败: {str(e)}")
                    continue
                
            # 重新加载页面使Cookies生效
            self.browser.refresh()
            self._human_delay(2, 3)
            self.logger.info("Cookies加载成功")
            return True
        except Exception as e:
            self.logger.error(f"加载Cookies失败: {str(e)}")
            import traceback
            self.logger.error(traceback.format_exc())
            return False

    def check_login_status(self):
        """检查是否已登录 - 增强版"""
        try:
            if not self._is_browser_valid():
                self.logger.error("浏览器实例无效，无法检查登录状态")
                return False
            
            # 保存当前URL，避免影响用户操作
            current_url = self.browser.current_url
            
            try:
                # 方法1：访问登录页面检查登录状态
                self.browser.get(self.login_url)
                self._human_delay(2, 3)  # 增加等待时间，确保页面完全加载
                
                # 增强的登录成功特征检测
                page_source = self.browser.page_source
                page_source_lower = page_source.lower()
                
                # 方法1.1：检查页面标题
                page_title = self.browser.title.lower()
                title_indicators = ["dashboard", "控制台", "首页", "账户"]
                for indicator in title_indicators:
                    if indicator in page_title:
                        self.logger.info(f"检测到登录成功特征(标题): {indicator}")
                        return True
                
                # 方法1.2：检查页面内容中的特征
                login_success_indicators = [
                    "欢迎回来",
                    "退出",
                    "登出",
                    "已登录",
                    "dashboard",
                    "控制台",
                    "首页",
                    "余额",
                    "账户信息",
                    "用户中心",
                    "个人中心",
                    "订单管理",
                    "我的资产",
                    "会员中心",
                    "signed in",
                    "user center",
                    "welcome"
                ]
                
                # 检查是否有登录成功的特征
                for indicator in login_success_indicators:
                    if indicator.lower() in page_source_lower:
                        self.logger.info(f"检测到登录成功特征: {indicator}")
                        return True
                
                # 方法2：检查URL变化 - 登录成功后可能会重定向到其他页面
                current_url_after_get = self.browser.current_url
                # 检查URL是否包含登录后的特定路径
                logged_in_paths = ["dashboard", "home", "main", "index", "user", "account", "member", "console"]
                if (current_url_after_get != self.login_url and 
                    ("login" not in current_url_after_get.lower() or 
                     any(path in current_url_after_get.lower() for path in logged_in_paths))):
                    self.logger.info(f"检测到URL变化，可能已登录: {current_url_after_get}")
                    return True
                
                # 方法3：检查Cookie中是否有登录相关的token或session
                cookies = self.browser.get_cookies()
                auth_cookie_names = ["token", "session", "auth", "login", "user", 
                                    "jwt", "access", "refresh", "_session_id",
                                    "remember_token", "auth_token", "user_id",
                                    "login_token", "identity", "sessionid"]
                has_auth_cookie = False
                for cookie in cookies:
                    cookie_name = cookie.get('name', '').lower()
                    cookie_value = cookie.get('value', '')
                    # 检查Cookie名称是否包含认证相关关键词，并且有值
                    for auth_name in auth_cookie_names:
                        if auth_name.lower() in cookie_name and cookie_value:
                            has_auth_cookie = True
                            self.logger.debug(f"检测到可能的认证Cookie: {cookie.get('name')}")
                            break
                    if has_auth_cookie:
                        break
                
                if has_auth_cookie:
                    self.logger.info("检测到认证Cookie，可能已登录")
                    return True
                
                # 方法4：检查是否存在特定的用户信息元素
                try:
                    # 查找可能包含用户名或用户信息的元素
                    user_elements = [
                        "//div[contains(@class, 'avatar')]",
                        "//img[contains(@class, 'avatar')]",
                        "//a[contains(@href, 'user')]",
                        "//a[contains(text(), '用户')]",
                        "//div[contains(text(), '余额')]"
                    ]
                    
                    for xpath in user_elements:
                        try:
                            elements = self.browser.find_elements(By.XPATH, xpath)
                            if elements and elements[0].is_displayed():
                                self.logger.info(f"检测到用户信息元素: {xpath}")
                                return True
                        except:
                            continue
                except Exception as e:
                    self.logger.debug(f"用户元素检查异常: {str(e)}")
                    pass
                
                # 方法5：额外检查 - 检查是否存在登录成功后的特定URL参数
                url_params = current_url_after_get.split('?')
                if len(url_params) > 1:
                    params = url_params[1].lower()
                    if 'success' in params or 'login=1' in params or 'token=' in params:
                        self.logger.info(f"检测到URL参数中的成功标记: {params}")
                        return True
                
                self.logger.info("当前未登录或登录已失效")
                return False
            finally:
                # 恢复用户原来的页面
                if current_url != self.login_url:
                    self.browser.get(current_url)
                    self._human_delay(0.5, 1)
        except Exception as e:
            self.logger.error(f"检查登录状态失败: {str(e)}")
            import traceback
            self.logger.error(traceback.format_exc())
            return False

    def _detect_captcha_box(self):
        """检测验证码输入框是否存在"""
        try:
            # 尝试多种可能的验证码输入框定位方式 - 增加更多选择器以提高兼容性
            captcha_selectors = [
                (By.ID, "captcha"),
                (By.ID, "verification-code"),
                (By.ID, "validate-code"),
                (By.ID, "verify-code"),
                (By.ID, "yzm"),
                (By.ID, "code"),
                (By.ID, "security-code"),
                (By.NAME, "captcha"),
                (By.NAME, "verification-code"),
                (By.NAME, "yzm"),
                (By.NAME, "code"),
                (By.XPATH, "//*[@id='verify']"),
                (By.XPATH, "//*[@id='loginForm']/div[3]/div[1]/div/label"),
                (By.XPATH, "//input[contains(@placeholder, '验证码')]"),
                (By.XPATH, "//input[contains(@placeholder, 'Verification')]"),
                (By.XPATH, "//input[contains(@class, 'captcha')]"),
                (By.XPATH, "//input[contains(@class, 'yzm')]"),
                (By.CSS_SELECTOR, "input[type='text'][placeholder*='验证码']"),
                (By.CSS_SELECTOR, "input[type='text'][placeholder*='Verification']"),
                (By.CSS_SELECTOR, "input[type='text'][placeholder*='code']"),
                (By.CSS_SELECTOR, "input[type='text'][placeholder*='yzm']"),
                (By.CSS_SELECTOR, "input[class*='captcha']"),
                (By.CSS_SELECTOR, "input[class*='verification']"),
                (By.CSS_SELECTOR, "input[class*='yzm']"),
                (By.CSS_SELECTOR, "input[class*='code']")
            ]
            
            for by, value in captcha_selectors:
                try:
                    captcha_input = WebDriverWait(self.browser, 3).until(
                        EC.presence_of_element_located((by, value))
                    )
                    if captcha_input.is_displayed() and captcha_input.is_enabled():
                        self.logger.info(f"验证码输入框已找到: {by}={value}")
                        return True
                except:
                    continue
            
            # 添加额外的检查：查看页面中是否有验证码图片元素
            try:
                captcha_image = WebDriverWait(self.browser, 3).until(
                    EC.presence_of_element_located((By.XPATH, "//img[contains(@src, 'captcha')]"))
                )
                if captcha_image.is_displayed():
                    self.logger.warning("检测到验证码图片，但未找到输入框。请在浏览器中手动输入验证码")
                    return True  # 即使没找到输入框，也标记为需要验证码
            except:
                pass
            
            self.logger.warning("未找到验证码输入框")
            return False
        except Exception as e:
            self.logger.error(f"检测验证码框时出错: {str(e)}")
            return False
    
    def login(self, username, password):
        """执行登录操作"""
        if not self._is_browser_valid():
            self.logger.error("浏览器未初始化或已失效，无法执行登录")
            # 尝试重新初始化浏览器
            self.logger.info("尝试重新初始化浏览器...")
            self._init_browser()
            if not self._is_browser_valid():
                return False
            
        try:
            self.browser.get(self.login_url)
            self.logger.info(f"已打开登录页面: {self.login_url}")
            self._human_delay(2, 3)
            
            # 输入用户名
            try:
                # 使用更灵活的定位方式，尝试多种ID
                username_ids = ["username", "user", "login-username"]
                username_input = None
                
                for username_id in username_ids:
                    try:
                        username_input = self._get_element_with_retry(By.ID, username_id, max_retry=1, timeout=3)
                        self.logger.info(f"使用ID '{username_id}' 找到用户名输入框")
                        break
                    except:
                        continue
                        
                if not username_input:
                    # 如果通过ID未找到，尝试通过name属性
                    try:
                        username_input = self._get_element_with_retry(By.NAME, "username", max_retry=1, timeout=3)
                        self.logger.info("使用name属性找到用户名输入框")
                    except:
                        # 尝试通过CSS选择器
                        try:
                            username_input = self._get_element_with_retry(By.CSS_SELECTOR, "input[type='text']", max_retry=1, timeout=3)
                            self.logger.info("使用CSS选择器找到用户名输入框")
                        except:
                            raise Exception("未找到用户名输入框")
                            
                username_input.clear()
                # 模拟人类输入速度
                for char in username:
                    username_input.send_keys(char)
                    self._human_delay(0.1, 0.3)
                self.logger.info("用户名输入完成")
            except Exception as e:
                self.logger.error(f"用户名输入失败: {str(e)}")
                import traceback
                self.logger.error(traceback.format_exc())
                return False
                
            self._human_delay(1, 2)
            
            # 输入密码
            try:
                # 使用更灵活的定位方式，尝试多种ID
                password_ids = ["password", "pass", "login-password"]
                password_input = None
                
                for password_id in password_ids:
                    try:
                        password_input = self._get_element_with_retry(By.ID, password_id, max_retry=1, timeout=3)
                        self.logger.info(f"使用ID '{password_id}' 找到密码输入框")
                        break
                    except:
                        continue
                        
                if not password_input:
                    # 如果通过ID未找到，尝试通过name属性
                    try:
                        password_input = self._get_element_with_retry(By.NAME, "password", max_retry=1, timeout=3)
                        self.logger.info("使用name属性找到密码输入框")
                    except:
                        # 尝试通过CSS选择器
                        try:
                            password_input = self._get_element_with_retry(By.CSS_SELECTOR, "input[type='password']", max_retry=1, timeout=3)
                            self.logger.info("使用CSS选择器找到密码输入框")
                        except:
                            raise Exception("未找到密码输入框")
                            
                password_input.clear()
                # 模拟人类输入速度
                for char in password:
                    password_input.send_keys(char)
                    self._human_delay(0.1, 0.3)
                self.logger.info("密码输入完成")
            except Exception as e:
                self.logger.error(f"密码输入失败: {str(e)}")
                import traceback
                self.logger.error(traceback.format_exc())
                return False
                
            self._human_delay(1, 2)
            
            # 检测验证码框
            captcha_required = self._detect_captcha_box()
            
            # 额外检查：即使未检测到验证码框，如果页面中包含"验证码"相关文字，也认为需要验证码
            try:
                if not captcha_required and "验证码" in self.browser.page_source:
                    self.logger.warning("页面包含验证码相关文字，可能需要手动输入验证码")
                    captcha_required = True
            except:
                pass
            
            # 特别提示用户验证码输入方式和手动登录流程
            self.logger.info("\n" + "="*60)
            self.logger.info("重要提示:")
            if captcha_required:
                self.logger.info("1. 验证码可能显示在浏览器中!")
            self.logger.info(f"2. 远程调试地址: http://localhost:{self.remote_debugging_port}")
            self.logger.info("3. 请在浏览器中完成登录操作")
            self.logger.info("4. 登录成功后，系统会自动检测到并继续后续操作")
            self.logger.info("5. 如果遇到问题，请刷新页面后重新尝试")
            self.logger.info("="*60 + "\n")
            
            # 使用线程来等待登录成功，避免阻塞UI
            self.login_thread = LoginWaitingThread(self)
            self.login_thread.login_success.connect(self._on_login_thread_success)
            self.login_thread.login_failed.connect(self._on_login_thread_failed)
            self.login_thread.start()
            
            # 立即返回，实际结果通过信号处理
            return True
        except Exception as e:
            self.logger.error(f"登录过程出错: {str(e)}")
            import traceback
            self.logger.error(traceback.format_exc())
            return False
    
    def _on_login_thread_success(self):
        """登录线程成功回调"""
        self.logger.info("登录成功")
        # 尝试保存Cookies，即使失败也继续返回登录成功
        self.save_cookies()
        self.login_success.emit()
    
    def _on_login_thread_failed(self, error_msg):
        """登录线程失败回调"""
        self.logger.error(f"登录超时或未成功: {error_msg}")
        self.login_failed.emit(error_msg)
    
    def _start_debug_port_monitor(self):
        """启动远程调试端口监控"""
        self.debug_monitor_active = True
        self.logger.info(f"开始监控远程调试端口: {self.remote_debugging_port}")
        
    def _stop_debug_port_monitor(self):
        """停止远程调试端口监控"""
        self.debug_monitor_active = False
        self.logger.info("已停止监控远程调试端口")
    
    def _restart_remote_debugging(self):
        """重启远程调试功能"""
        try:
            self.logger.info("尝试重启远程调试功能...")
            
            # 保存当前的cookie和登录状态
            current_url = None
            if self.browser:
                try:
                    current_url = self.browser.current_url
                except:
                    pass
                
                # 关闭当前浏览器
                try:
                    self.browser.quit()
                except:
                    pass
            
            # 使用相同的端口重新初始化浏览器
            self._init_browser()
            
            # 如果成功重新初始化，尝试恢复到之前的URL
            if self.browser and current_url:
                try:
                    self.browser.get(current_url)
                except:
                    pass
            
            self.logger.info("远程调试功能重启完成")
        except Exception as e:
            self.logger.error(f"重启远程调试功能失败: {str(e)}")
            self._log_error_details("重启远程调试功能", str(e))

class LoginWaitingThread(QThread):
    """登录等待线程，用于在后台检查登录状态，避免阻塞UI"""
    login_success = pyqtSignal()
    login_failed = pyqtSignal(str)
    
    def __init__(self, login_module):
        super().__init__()
        self.login_module = login_module
        self.running = True
    
    def run(self):
        """线程运行函数"""
        start_time = time.time()
        login_success = False
        last_status_check = 0
        status_check_interval = 30  # 状态检查间隔(秒) - 增加到30秒减少检查频率
        skip_auto_restart = False  # 标记是否跳过自动重启
        
        try:
            # 启动远程调试状态监控
            self.login_module._start_debug_port_monitor()
            
            while self.running and time.time() - start_time < 300:  # 5分钟超时
                time.sleep(random.uniform(3, 5))  # 每3-5秒检查一次
                
                # 特别提示：每60秒主动提醒用户系统正在工作
                elapsed_time = time.time() - start_time
                if int(elapsed_time) % 60 == 0 and elapsed_time > 0:
                    self.login_module.logger.info(f"系统持续监控中... ({int(elapsed_time)}秒)")
                
                # 检查浏览器是否仍有效
                if not self.login_module._is_browser_valid():
                    self.login_module.logger.error("浏览器实例已失效，登录过程中断")
                    # 尝试重新初始化浏览器继续检查
                    self.login_module.logger.info("尝试重新初始化浏览器...")
                    # 在线程中不执行UI相关操作
                    self.login_module._init_browser()
                    if not self.login_module._is_browser_valid():
                        break
                
                # 检查远程调试端口状态
                current_time = time.time()
                if current_time - last_status_check > status_check_interval:
                    last_status_check = current_time
                    if not self.login_module._is_port_in_use(self.login_module.remote_debugging_port) and not skip_auto_restart:
                        self.login_module.logger.warning(f"远程调试端口 {self.login_module.remote_debugging_port} 无响应，尝试重新启用...")
                        # 提示用户即将重启
                        self.login_module.status_updated.emit("远程调试端口无响应，3秒后将尝试重新连接...")
                        time.sleep(3)  # 给用户3秒时间注意
                        # 重启远程调试功能
                        self.login_module._restart_remote_debugging()
                        # 重启后暂时跳过下一次检查
                        skip_auto_restart = True
                    elif skip_auto_restart:
                        # 重置跳过标记，允许下次检查
                        skip_auto_restart = False
                
                # 检查是否登录成功
                if self.login_module.check_login_status():
                    login_success = True
                    break
                    
                # 显示剩余等待时间
                elapsed_time = time.time() - start_time
                remaining_time = 300 - elapsed_time
                remaining_text = f"等待登录中... 剩余时间: {int(remaining_time/60)}分{int(remaining_time%60)}秒"
                self.login_module.logger.info(remaining_text)
                self.login_module.status_updated.emit(remaining_text)
        except Exception as e:
            self.login_module.logger.error(f"登录等待线程异常: {str(e)}")
            import traceback
            self.login_module.logger.error(traceback.format_exc())
        finally:
            # 停止远程调试监控
            self.login_module._stop_debug_port_monitor()
        
        if login_success:
            self.login_success.emit()
        else:
            self.login_failed.emit("登录超时或未成功")
    
    def stop(self):
        """停止线程"""
        self.running = False
        self.wait(1000)  # 等待线程结束，最多等待1秒
            
    def _start_debug_port_monitor(self):
        """启动远程调试端口监控"""
        # 这里可以实现一个简单的监控线程来检查远程调试端口状态
        self.debug_monitor_active = True
        self.logger.info(f"开始监控远程调试端口: {self.remote_debugging_port}")
        
    def _stop_debug_port_monitor(self):
        """停止远程调试端口监控"""
        self.debug_monitor_active = False
        self.logger.info("已停止监控远程调试端口")
        
    def _restart_remote_debugging(self):
        """重启远程调试功能"""
        try:
            self.logger.info("尝试重启远程调试功能...")
            
            # 保存当前的cookie和登录状态
            current_url = None
            if self.browser:
                try:
                    current_url = self.browser.current_url
                except:
                    pass
                
                # 关闭当前浏览器
                try:
                    self.browser.quit()
                except:
                    pass
            
            # 使用相同的端口重新初始化浏览器
            self._init_browser()
            
            # 如果成功重新初始化，尝试恢复到之前的URL
            if self.browser and current_url:
                try:
                    self.browser.get(current_url)
                except:
                    pass
            
            self.logger.info("远程调试功能重启完成")
        except Exception as e:
            self.logger.error(f"重启远程调试功能失败: {str(e)}")
            self._log_error_details("重启远程调试功能", str(e))

# 使用示例
if __name__ == "__main__":
    login_module = LoginModule()
    
    try:
        # 尝试加载已保存的Cookies
        if login_module.load_cookies() and login_module.check_login_status():
            print("使用已保存的登录状态")
        else:
            # 执行登录
            username = "your_username"  # 替换为实际用户名
            password = "your_password"  # 替换为实际密码
            login_module.login(username, password)
            
    finally:
        # 关闭浏览器
        login_module.close_browser()