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
from playwright.sync import sync_playwright
from playwright.async_api import async_playwright, Playwright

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
        self.browser = None  # Playwright浏览器实例
        self.page = None     # Playwright页面实例
        self.playwright = None  # Playwright实例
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
        self.browser_type = "chromium"  # 默认使用chromium，也可改为webkit或firefox
        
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

    def get_module_name(self):
        """获取模块名称"""
        return "登录模块"
        
    def init_ui(self):
        """初始化UI界面，与原代码保持一致"""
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
        self.username_edit.textChanged.connect(lambda: self._on_config_field_changed("username", self.username_edit.text()))
        config_layout.addRow("用户名:", self.username_edit)
        
        # 密码输入框
        self.password_edit = QLineEdit()
        self.password_edit.setPlaceholderText("请输入密码")
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.returnPressed.connect(self.on_return_pressed)
        self.password_edit.textChanged.connect(lambda: self._on_config_field_changed("password", self.password_edit.text()))
        config_layout.addRow("密码:", self.password_edit)
        
        # 浏览器类型选择
        self.browser_type_combo = QComboBox()
        self.browser_type_combo.addItems(["chromium", "firefox", "webkit"])
        self.browser_type_combo.currentTextChanged.connect(lambda: self._on_config_field_changed("browser_type", self.browser_type_combo.currentText()))
        config_layout.addRow("浏览器类型:", self.browser_type_combo)
        
        # 浏览器启动位置选择
        self.browser_position_combo = QComboBox()
        self.browser_position_combo.addItems(["默认位置", "左上", "右上", "左下", "右下", "全屏"])
        self.browser_position_combo.currentTextChanged.connect(lambda: self._on_config_field_changed("browser_position", self.browser_position_combo.currentText()))
        config_layout.addRow("浏览器位置:", self.browser_position_combo)
        
        # 自动登录选项
        self.auto_login_check = QCheckBox("启动时自动登录")
        self.auto_login_check.stateChanged.connect(lambda: self._on_config_field_changed("auto_login", self.auto_login_check.isChecked()))
        config_layout.addRow(self.auto_login_check)
        
        # 记住密码选项
        self.remember_password_check = QCheckBox("记住密码")
        self.remember_password_check.stateChanged.connect(lambda: self._on_config_field_changed("remember_password", self.remember_password_check.isChecked()))
        config_layout.addRow(self.remember_password_check)
        
        # 无头模式选项
        self.headless_mode_check = QCheckBox("使用无头模式")
        self.headless_mode_check.stateChanged.connect(lambda: self._on_config_field_changed("use_headless_mode", self.headless_mode_check.isChecked()))
        config_layout.addRow(self.headless_mode_check)
        
        # 远程调试视图选项
        self.remote_view_check = QCheckBox("启用远程调试视图")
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
    
    # 以下是与原代码相同的事件处理方法
    def on_return_pressed(self):
        """处理Enter键按下事件"""
        self.start_auto_login()
        
    def _on_config_field_changed(self, field_name, value):
        """当配置字段变更时的处理方法"""
        self.main_config[field_name] = value
        self.config_changed.emit(field_name, value)
        if field_name in ['use_headless_mode', 'enable_remote_view', 'browser_type']:
            self.save_config()
            
    def on_config_changed(self, *args):
        """处理来自全局配置管理器的配置变更"""
        if len(args) == 2:
            field_name, value = args
            module_name = "unknown"
        elif len(args) == 3:
            module_name, field_name, value = args
        else:
            return
            
        if module_name != "LoginModule":
            if field_name == "remote_debugging_port":
                old_port = self.remote_debugging_port
                self.remote_debugging_port = value
                if self.is_browser_active and old_port != value:
                    self.logger.info(f"检测到远程调试端口变更，从 {old_port} 变更为 {value}")
            elif field_name == "use_headless_mode" and hasattr(self, 'headless_mode_check'):
                self.use_headless_mode = value
                self.headless_mode_check.setChecked(value)
            elif field_name == "browser_type" and hasattr(self, 'browser_type_combo'):
                index = self.browser_type_combo.findText(value)
                if index >= 0:
                    self.browser_type_combo.setCurrentIndex(index)
                    self.browser_type = value
        
    def load_config(self):
        """加载配置文件"""
        try:
            if self.main_window and hasattr(self.main_window, 'config_manager'):
                module_config = self.main_window.config_manager.get_module_config("LoginModule")
                if module_config:
                    if 'remote_debugging_port' in module_config:
                        self.remote_debugging_port = module_config['remote_debugging_port']
                    
                    if hasattr(self, 'username_edit') and 'username' in module_config:
                        self.username_edit.setText(module_config['username'])
                    if hasattr(self, 'password_edit') and 'password' in module_config:
                        self.password_edit.setText(module_config['password'])
                    if hasattr(self, 'browser_type_combo') and 'browser_type' in module_config:
                        index = self.browser_type_combo.findText(module_config['browser_type'])
                        if index >= 0:
                            self.browser_type_combo.setCurrentIndex(index)
                            self.browser_type = module_config['browser_type']
                    if hasattr(self, 'browser_position_combo') and 'browser_position' in module_config:
                        index = self.browser_position_combo.findText(module_config['browser_position'])
                        if index >= 0:
                            self.browser_position_combo.setCurrentIndex(index)
                    if hasattr(self, 'auto_login_check') and 'auto_login' in module_config:
                        self.auto_login_check.setChecked(module_config['auto_login'])
                    if hasattr(self, 'remember_password_check') and 'remember_password' in module_config:
                        self.remember_password_check.setChecked(module_config['remember_password'])
                    
                    if hasattr(self, 'headless_mode_check') and 'use_headless_mode' in module_config:
                        self.headless_mode_check.setChecked(module_config['use_headless_mode'])
                        self.use_headless_mode = module_config['use_headless_mode']
                    if hasattr(self, 'remote_view_check') and 'enable_remote_view' in module_config:
                        self.remote_view_check.setChecked(module_config['enable_remote_view'])
                        self.enable_remote_view = module_config['enable_remote_view']
                    
                    self.logger.info(f"从全局配置管理器加载配置成功")
                    return
                
            if os.path.exists(self.config_path):
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    if 'remote_debugging_port' in config:
                        self.remote_debugging_port = config['remote_debugging_port']
                    
                    if hasattr(self, 'username_edit') and 'username' in config:
                        self.username_edit.setText(config['username'])
                    if hasattr(self, 'password_edit') and 'password' in config:
                        self.password_edit.setText(config['password'])
                    if hasattr(self, 'browser_type_combo') and 'browser_type' in config:
                        index = self.browser_type_combo.findText(config['browser_type'])
                        if index >= 0:
                            self.browser_type_combo.setCurrentIndex(index)
                            self.browser_type = config['browser_type']
                    if hasattr(self, 'browser_position_combo') and 'browser_position' in config:
                        index = self.browser_position_combo.findText(config['browser_position'])
                        if index >= 0:
                            self.browser_position_combo.setCurrentIndex(index)
                    if hasattr(self, 'auto_login_check') and 'auto_login' in config:
                        self.auto_login_check.setChecked(config['auto_login'])
                    if hasattr(self, 'remember_password_check') and 'remember_password' in config:
                        self.remember_password_check.setChecked(config['remember_password'])
                    
                    if hasattr(self, 'headless_mode_check') and 'use_headless_mode' in config:
                        self.headless_mode_check.setChecked(config['use_headless_mode'])
                        self.use_headless_mode = config['use_headless_mode']
                    if hasattr(self, 'remote_view_check') and 'enable_remote_view' in config:
                        self.remote_view_check.setChecked(config['enable_remote_view'])
                        self.enable_remote_view = config['enable_remote_view']
                    
                    self.logger.info(f"配置文件加载成功: {self.config_path}")
                    if self.main_window and hasattr(self.main_window, 'config_manager'):
                        self.main_window.config_manager.set_module_config("LoginModule", config)
        except Exception as e:
            self.logger.warning(f"加载配置文件失败，使用默认配置: {str(e)}")

    def save_config(self):
        """保存配置文件"""
        try:
            config = {
                'remote_debugging_port': self.remote_debugging_port,
                'browser_type': self.browser_type,
                'last_used': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            }
            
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
            
            if hasattr(self, 'headless_mode_check'):
                config['use_headless_mode'] = self.headless_mode_check.isChecked()
                self.use_headless_mode = self.headless_mode_check.isChecked()
            if hasattr(self, 'remote_view_check'):
                config['enable_remote_view'] = self.remote_view_check.isChecked()
                self.enable_remote_view = self.remote_view_check.isChecked()
            
            if self.main_window and hasattr(self.main_window, 'config_manager'):
                self.main_window.config_manager.set_module_config("LoginModule", config)
                self.logger.info(f"配置已保存至全局配置管理器")
            else:
                with open(self.config_path, 'w', encoding='utf-8') as f:
                    json.dump(config, f, ensure_ascii=False, indent=2)
                self.logger.info(f"配置已保存至 {self.config_path}")
                
            for key, value in config.items():
                self.config_changed.emit(key, value)
        except Exception as e:
            self.logger.error(f"保存配置失败: {str(e)}")

    def _init_browser(self):
        """初始化Playwright浏览器配置"""
        self._cleanup_temp_files()
        
        try:
            # 检查远程调试端口是否被占用
            if self._is_port_in_use(self.remote_debugging_port):
                self.logger.warning(f"端口 {self.remote_debugging_port} 已被占用，尝试使用其他端口")
                self.remote_debugging_port = self._find_available_port()
                self.logger.info(f"使用新端口: {self.remote_debugging_port}")
                self.save_config()
            
            # 清理旧的临时目录
            if os.path.exists(self.temp_profile_dir):
                shutil.rmtree(self.temp_profile_dir, ignore_errors=True)
                self.logger.info(f"已清理旧的临时配置目录: {self.temp_profile_dir}")
            
            # 启动Playwright
            self.playwright = sync_playwright().start()
            
            # 根据选择的浏览器类型启动浏览器
            if self.browser_type == "chromium":
                browser_launcher = self.playwright.chromium
            elif self.browser_type == "firefox":
                browser_launcher = self.playwright.firefox
            else:  # webkit
                browser_launcher = self.playwright.webkit
            
            # 配置浏览器启动选项
            launch_options = {
                "headless": self.use_headless_mode,
                "user_data_dir": self.temp_profile_dir,
                "args": [
                    f"--remote-debugging-port={self.remote_debugging_port}",
                    "--remote-debugging-address=localhost",
                    "--no-sandbox",
                    "--disable-dev-shm-usage"
                ]
            }
            
            # 非无头模式下最大化窗口
            if not self.use_headless_mode:
                launch_options["args"].append("--start-maximized")
            
            # 启动浏览器
            self.browser = browser_launcher.launch(**launch_options)
            self.page = self.browser.new_page()
            
            # 规避自动化检测
            self.page.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', {
                    get: () => undefined
                });
            """)
            
            self.is_browser_active = True
            self.last_browser_check = time.time()
            
            self.logger.info(f"{self.browser_type}浏览器初始化成功")
            
            # 构建远程调试URL
            remote_debug_url = f"http://localhost:{self.remote_debugging_port}"
            self.logger.info(f"远程调试地址: {remote_debug_url}")
            
            if self.use_headless_mode:
                try:
                    self.status_updated.emit(f"无头模式已启用，远程调试地址: {remote_debug_url}")
                    self.logger.info(f"无头模式已启用，远程调试地址: {remote_debug_url}")
                    
                    if self.main_window and hasattr(self.main_window, 'module_manager'):
                        self.main_window.module_manager.update_shared_resource("remote_debugging_port", self.remote_debugging_port)
                        self.main_window.module_manager.update_shared_resource("is_headless_mode", self.use_headless_mode)
                        
                    self.config_changed.emit("remote_debugging_port", self.remote_debugging_port)
                    self.config_changed.emit("use_headless_mode", self.use_headless_mode)
                    self.config_changed.emit("is_headless_mode", self.use_headless_mode)
                    
                except Exception as e:
                    self.logger.error(f"设置远程调试信息时出错: {str(e)}")
                    self.status_updated.emit(f"远程调试配置已完成，但通知远程视图模块失败")
            
            # 检查浏览器是否正常运行
            if self._is_browser_responsive():
                self.logger.info("浏览器已准备就绪")
                self.browser_ready.emit(self.browser)
                self._set_browser_position()
            else:
                self.logger.error("浏览器无响应")
                self._close_browser_resources()
                
        except Exception as e:
            self.logger.error(f"浏览器初始化失败: {str(e)}")
            self._close_browser_resources()
            self._log_error_details("初始化浏览器", str(e))
            self._init_browser_fallback()

    def _init_browser_fallback(self):
        """备用浏览器初始化方法"""
        try:
            self.logger.info("尝试使用备用方法初始化浏览器...")
            
            if self.playwright:
                self.playwright.stop()
                
            self.playwright = sync_playwright().start()
            
            # 使用默认浏览器类型
            browser_launcher = self.playwright.chromium
            
            # 更简单的配置
            self.browser = browser_launcher.launch(
                headless=self.use_headless_mode,
                args=["--no-sandbox", "--disable-dev-shm-usage"]
            )
            self.page = self.browser.new_page()
            
            self.is_browser_active = True
            self.last_browser_check = time.time()
            
            self.logger.info("备用浏览器初始化成功")
            if self._is_browser_responsive():
                self.browser_ready.emit(self.browser)
                self._set_browser_position()
        except Exception as e:
            self.logger.error(f"备用浏览器初始化也失败: {str(e)}")
            self._close_browser_resources()
            self._log_error_details("备用浏览器初始化", str(e))
            
    def _cleanup_temp_files(self):
        """清理临时文件"""
        try:
            if os.path.exists(self.temp_profile_dir):
                try:
                    shutil.rmtree(self.temp_profile_dir, ignore_errors=True)
                    self.logger.info(f"已清理旧的临时配置目录: {self.temp_profile_dir}")
                except PermissionError:
                    self.logger.warning(f"无法正常删除临时目录，权限被拒绝: {self.temp_profile_dir}")
                except Exception as inner_e:
                    self.logger.warning(f"清理临时目录时出错: {str(inner_e)}")
            
            for item in os.listdir('.'):
                if item.startswith('temp_browser_profile_') and os.path.isdir(item):
                    try:
                        shutil.rmtree(item, ignore_errors=True)
                        self.logger.info(f"已清理残留的临时配置目录: {item}")
                    except Exception as cleanup_e:
                        self.logger.warning(f"清理残留临时目录 {item} 时出错: {str(cleanup_e)}")
        except Exception as e:
            self.logger.warning(f"清理临时文件时出错: {str(e)}")
    
    def closeEvent(self, event):
        """窗口关闭事件处理"""
        self.logger.info("准备关闭登录模块...")
        
        self.is_running = False
        
        if hasattr(self, 'login_thread') and self.login_thread and self.login_thread.isRunning():
            self.logger.info("停止登录线程...")
            self.login_thread.stop()
            self.login_thread.wait(2000)
            self.logger.info("登录线程已停止")
        
        if hasattr(self, 'debug_monitor_active') and self.debug_monitor_active:
            self._stop_debug_port_monitor()
        
        import threading
        cleanup_thread = threading.Thread(target=self._async_cleanup, daemon=True)
        cleanup_thread.start()
        
        event.accept()
        self.logger.info("登录模块窗口已关闭")
        
    def _async_cleanup(self):
        """异步执行资源清理"""
        try:
            self.logger.info("开始异步清理临时文件...")
            self._cleanup_temp_files()
            self.logger.info("资源清理完成")
        except Exception as e:
            self.logger.error(f"异步清理过程中出错: {str(e)}")
    
    def _close_browser_resources(self):
        """关闭浏览器资源"""
        try:
            if self.page:
                self.page.close()
                self.page = None
            if self.browser:
                self.browser.close()
                self.browser = None
            if self.playwright:
                self.playwright.stop()
                self.playwright = None
        except Exception as e:
            self.logger.warning(f"关闭浏览器资源时出错: {str(e)}")
        finally:
            self.is_browser_active = False
            
    def close_browser(self):
        """关闭浏览器"""
        self._close_browser_resources()
        self.status_updated.emit("浏览器已关闭")
        self.logger.info("浏览器已手动关闭")
            
    def _is_browser_responsive(self):
        """检查浏览器是否响应"""
        try:
            if self.page:
                self.page.evaluate("1 + 1")
                return True
            return False
        except Exception:
            return False
        
    def _log_error_details(self, operation, error_message):
        """记录详细错误日志"""
        import traceback
        self.logger.error(f"{operation} 异常详情:")
        self.logger.error(traceback.format_exc())
        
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
        if not self.browser or not self.is_browser_active:
            return False
        return self._is_browser_responsive()
    
    def _is_port_in_use(self, port):
        """检查端口是否被占用"""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                return s.connect_ex(('localhost', port)) == 0
        except Exception as e:
            self.logger.warning(f"检查端口 {port} 时出错: {str(e)}")
            return False
    
    def _find_available_port(self, start=9222, end=9300):
        """寻找可用端口"""
        for port in range(start, end):
            if not self._is_port_in_use(port):
                return port
        return random.randint(1024, 65535)
    
    def _set_browser_position(self):
        """设置浏览器窗口位置"""
        if not self.page or self.use_headless_mode:
            return
            
        position = self.browser_position_combo.currentText()
        try:
            if position == "左上":
                self.page.set_viewport_size({"width": 1024, "height": 768})
                self.page.locator("body").evaluate("""() => {
                    window.moveTo(0, 0);
                }""")
            elif position == "右上":
                self.page.set_viewport_size({"width": 1024, "height": 768})
                self.page.locator("body").evaluate("""() => {
                    const screenWidth = window.screen.availWidth;
                    window.moveTo(screenWidth - 1024, 0);
                }""")
            elif position == "左下":
                self.page.set_viewport_size({"width": 1024, "height": 768})
                self.page.locator("body").evaluate("""() => {
                    const screenHeight = window.screen.availHeight;
                    window.moveTo(0, screenHeight - 768);
                }""")
            elif position == "右下":
                self.page.set_viewport_size({"width": 1024, "height": 768})
                self.page.locator("body").evaluate("""() => {
                    const screenWidth = window.screen.availWidth;
                    const screenHeight = window.screen.availHeight;
                    window.moveTo(screenWidth - 1024, screenHeight - 768);
                }""")
            elif position == "全屏":
                self.page.locator("body").evaluate("""() => {
                    window.moveTo(0, 0);
                    window.resizeTo(window.screen.availWidth, window.screen.availHeight);
                }""")
        except Exception as e:
            self.logger.warning(f"设置浏览器位置失败: {str(e)}")
    
    def _human_delay(self, min_sec=1, max_sec=3):
        """模拟人类操作延迟"""
        time.sleep(random.uniform(min_sec, max_sec))
    
    def _is_browser_valid(self):
        """检查浏览器实例是否有效"""
        return self.browser is not None and self.page is not None and self._is_browser_responsive()
    
    def save_cookies(self):
        """保存Cookies"""
        try:
            if not self.page:
                self.logger.warning("无法保存Cookies，页面实例不存在")
                return False
                
            cookies = self.page.context.cookies()
            with open(self.cookies_path, 'w', encoding='utf-8') as f:
                json.dump(cookies, f, ensure_ascii=False, indent=2)
            self.logger.info(f"Cookies已保存至 {self.cookies_path}")
            return True
        except Exception as e:
            self.logger.error(f"保存Cookies失败: {str(e)}")
            return False
    
    def load_cookies(self):
        """加载Cookies"""
        try:
            if not self.page or not os.path.exists(self.cookies_path):
                return False
                
            with open(self.cookies_path, 'r', encoding='utf-8') as f:
                cookies = json.load(f)
            
            # 先导航到登录页面，确保域名匹配
            self.page.goto(self.login_url, wait_until="domcontentloaded", timeout=30000)
            self.page.context.add_cookies(cookies)
            # 重新加载页面使Cookies生效
            self.page.reload(wait_until="domcontentloaded", timeout=30000)
            self.logger.info(f"Cookies已从 {self.cookies_path} 加载")
            return True
        except Exception as e:
            self.logger.warning(f"加载Cookies失败: {str(e)}")
            return False
    
    def check_login_status(self):
        """检查登录状态"""
        try:
            if not self.page:
                return False
                
            # 这里需要根据实际网站的登录状态标识进行修改
            # 示例：检查是否存在用户名元素或退出按钮
            try:
                # 尝试找到登录后的元素
                self.page.wait_for_selector("css=some-logged-in-indicator", timeout=5000)
                return True
            except:
                return False
        except Exception as e:
            self.logger.error(f"检查登录状态失败: {str(e)}")
            return False
    
    def login(self, username, password):
        """执行登录操作"""
        try:
            if not self.page:
                self.logger.error("页面实例不存在，无法执行登录")
                return False
                
            # 导航到登录页面
            self.status_updated.emit("正在打开登录页面...")
            self.page.goto(self.login_url, wait_until="domcontentloaded", timeout=60000)
            self._human_delay(2, 3)
            
            # 输入用户名（请根据实际页面的选择器修改）
            self.status_updated.emit("正在输入用户名...")
            username_input = self.page.wait_for_selector("css=input[name='username']", timeout=10000)
            username_input.fill(username)
            self._human_delay(0.5, 1.5)
            
            # 输入密码（请根据实际页面的选择器修改）
            self.status_updated.emit("正在输入密码...")
            password_input = self.page.wait_for_selector("css=input[name='password']", timeout=10000)
            password_input.fill(password)
            self._human_delay(0.5, 1.5)
            
            # 点击登录按钮（请根据实际页面的选择器修改）
            self.status_updated.emit("正在尝试登录...")
            login_button = self.page.wait_for_selector("css=button[type='submit']", timeout=10000)
            login_button.click()
            
            # 等待登录完成（请根据实际情况修改等待条件）
            self.page.wait_for_url("**/dashboard**", timeout=60000)  # 假设登录后跳转到dashboard
            self._human_delay(2, 3)
            
            # 检查登录状态
            if self.check_login_status():
                self.save_cookies()
                return True
            else:
                self.logger.error("登录验证失败，未检测到登录状态")
                return False
                
        except Exception as e:
            self.logger.error(f"登录过程出错: {str(e)}")
            self._log_error_details("登录操作", str(e))
            return False
    
    def _perform_auto_login(self, username, password):
        """执行自动登录"""
        try:
            if self.load_cookies() and self.check_login_status():
                self.logger.info("使用已保存的登录状态")
                return True
            
            return self.login(username, password)
        except Exception as e:
            self.logger.error(f"自动登录过程出错: {str(e)}")
            self._log_error_details("自动登录", str(e))
            return False

    def _perform_manual_login(self):
        """执行手动登录"""
        try:
            if not self.page:
                self.logger.error("页面实例不存在，无法执行手动登录")
                return False
                
            self.page.goto(self.login_url, wait_until="domcontentloaded", timeout=60000)
            self.logger.info("已打开登录页面，请手动登录")
            
            start_time = time.time()
            login_success = False
            
            while time.time() - start_time < 600:  # 10分钟超时
                self._human_delay(5, 10)
                
                if not self._is_browser_valid():
                    self.logger.error("浏览器实例已失效，登录过程中断")
                    break
                
                if self.check_login_status():
                    login_success = True
                    break
                    
                elapsed_time = time.time() - start_time
                remaining_time = 600 - elapsed_time
                self.logger.info(f"等待手动登录中... 剩余时间: {int(remaining_time/60)}分{int(remaining_time%60)}秒")
                self.status_updated.emit(f"等待手动登录中... 剩余时间: {int(remaining_time/60)}分{int(remaining_time%60)}秒")
            
            if login_success:
                self.logger.info("手动登录成功")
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
        
        self.is_running = True
        
        while retries < max_retries:
            self.status_updated.emit(f"正在准备自动登录... (尝试 {retries+1}/{max_retries})")
            try:
                username = self.username_edit.text()
                password = self.password_edit.text()
                
                if not username or not password:
                    self.login_failed.emit("用户名和密码不能为空")
                    self.is_running = False
                    return
                    
                # 如果浏览器未初始化或已关闭，重新初始化
                if not self._check_browser_status():
                    self.status_updated.emit("浏览器未就绪，正在重新初始化...")
                    self._init_browser()
                    if not self._check_browser_status():
                        retries += 1
                        self.status_updated.emit(f"浏览器初始化失败，将在3秒后重试 ({retries}/{max_retries})")
                        time.sleep(3)
                        continue
                
                # 执行自动登录
                login_success = self._perform_auto_login(username, password)
                
                if login_success:
                    self.login_success.emit()
                    self.login_completed.emit(True)
                    self.is_running = False
                    return
                else:
                    retries += 1
                    if retries < max_retries:
                        self.status_updated.emit(f"登录失败，将在5秒后重试 ({retries}/{max_retries})")
                        time.sleep(5)
                        # 关闭当前浏览器，重试时会重新初始化
                        self.close_browser()
            
            except Exception as e:
                retries += 1
                self.logger.error(f"自动登录尝试 {retries} 失败: {str(e)}")
                self.status_updated.emit(f"登录过程出错，将在5秒后重试 ({retries}/{max_retries})")
                time.sleep(5)
                self.close_browser()
        
        self.login_failed.emit(f"超过最大重试次数 ({max_retries}次)，登录失败")
        self.login_completed.emit(False)
        self.is_running = False
    
    def start_manual_login(self):
        """启动手动登录"""
        self.is_running = True
        
        try:
            if not self._check_browser_status():
                self.status_updated.emit("浏览器未就绪，正在初始化...")
                self._init_browser()
                if not self._check_browser_status():
                    self.login_failed.emit("浏览器初始化失败，无法进行手动登录")
                    self.is_running = False
                    return
            
            login_success = self._perform_manual_login()
            
            if login_success:
                self.login_success.emit()
                self.login_completed.emit(True)
            else:
                self.login_failed.emit("手动登录超时或未成功")
                self.login_completed.emit(False)
                
        except Exception as e:
            self.logger.error(f"手动登录出错: {str(e)}")
            self.login_failed.emit(f"手动登录出错: {str(e)}")
            self.login_completed.emit(False)
        
        self.is_running = False
    
    def on_login_success(self):
        """登录成功处理"""
        self.status_updated.emit("登录成功！")
        self.logger.info("登录成功")
        QMessageBox.information(self, "成功", "登录成功！")
        self.save_config()
    
    def on_login_failed(self, message):
        """登录失败处理"""
        self.status_updated.emit(f"登录失败: {message}")
        self.logger.error(f"登录失败: {message}")
        QMessageBox.critical(self, "失败", f"登录失败: {message}")
    
    def on_login_completed(self, success):
        """登录完成处理"""
        self.logger.info(f"登录过程已完成，成功: {success}")
    
    def on_status_updated(self, message):
        """状态更新处理"""
        self.status_label.setText(message)
        self.logger.info(message)
    
    def on_browser_ready(self, browser):
        """浏览器就绪处理"""
        self.status_updated.emit("浏览器已准备就绪")
