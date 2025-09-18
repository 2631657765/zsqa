import sys
import json
import os
import sys
import time
from PyQt5.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit, QTextEdit, QTabWidget, QGroupBox, QFormLayout
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QObject
import requests

# 导入API认证模块
from api_auth_module import ApiAuthManager, ApiLoginThread

# 模拟模块管理器
class ModuleManager:
    def __init__(self):
        self.modules = {}
        self.shared_resources = {}
        
    def register_module(self, module_name, module_instance):
        self.modules[module_name] = module_instance
        print(f"模块已注册: {module_name}")
        
    def get_module(self, module_name):
        return self.modules.get(module_name)
        
    def update_shared_resource(self, key, value):
        self.shared_resources[key] = value
        print(f"共享资源已更新: {key} = {value}")
        
    def get_shared_resource(self, key):
        return self.shared_resources.get(key)

# 模拟配置管理器
class ConfigManager(QObject):
    config_changed = pyqtSignal(str, object)
    
    def __init__(self, default_config=None):
        super().__init__()
        self.config = default_config or {}
        
    def get_config(self, key, default=None):
        return self.config.get(key, default)
        
    def set_config(self, key, value):
        old_value = self.config.get(key)
        if old_value != value:
            self.config[key] = value
            self.config_changed.emit(key, value)
            return True
        return False
        
    def on_config_changed(self, key, value):
        print(f"配置已更改: {key} = {value}")

# 主窗口类 - 用于测试API模块
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        # 设置窗口属性
        self.setWindowTitle("API模块测试界面")
        self.setGeometry(100, 100, 900, 600)
        
        # 初始化模块管理器
        self.module_manager = ModuleManager()
        
        # 初始化配置管理器
        self.config_manager = ConfigManager({
            "api_base_url": "https://api.example.com",
            "timeout": 30,
            "retry_count": 3
        })
        
        # 初始化UI
        self.init_ui()
        
        # 初始化API认证模块
        self.init_api_module()
    
    def init_api_module(self):
        # 初始化API认证模块
        self.api_manager = ApiAuthManager(self.config_manager.config)
        
        # 连接API模块的信号
        self.api_manager.auth_success.connect(self.on_login_success)
        self.api_manager.auth_failed.connect(self.on_login_failed)
        
        # 创建登录线程
        self.login_thread = None
    
    def init_ui(self):
        # 创建主布局
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        
        # 创建标签页
        self.tab_widget = QTabWidget()
        main_layout.addWidget(self.tab_widget)
        
        # 创建API测试标签页
        self.create_api_test_tab()
        
        # 创建日志标签页
        self.create_log_tab()
        
        # 创建状态栏
        self.status_label = QLabel("就绪")
        self.statusBar().addWidget(self.status_label)
        
    def create_api_test_tab(self):
        api_tab = QWidget()
        api_layout = QVBoxLayout(api_tab)
        
        # API配置组
        config_group = QGroupBox("API配置")
        config_form = QFormLayout()
        
        self.api_base_url_edit = QLineEdit(self.config_manager.get_config("api_base_url"))
        self.timeout_edit = QLineEdit(str(self.config_manager.get_config("timeout")))
        self.retry_count_edit = QLineEdit(str(self.config_manager.get_config("retry_count")))
        
        config_form.addRow("API基础URL:", self.api_base_url_edit)
        config_form.addRow("超时时间(秒):", self.timeout_edit)
        config_form.addRow("重试次数:", self.retry_count_edit)
        
        # 保存配置按钮
        save_config_btn = QPushButton("保存配置")
        save_config_btn.clicked.connect(self.save_api_config)
        
        # 登录组
        login_group = QGroupBox("用户登录")
        login_form = QFormLayout()
        
        self.username_edit = QLineEdit()
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        
        login_form.addRow("用户名:", self.username_edit)
        login_form.addRow("密码:", self.password_edit)
        
        # 登录按钮
        self.login_btn = QPushButton("登录")
        self.login_btn.clicked.connect(self.login)
        
        # 登出按钮
        self.logout_btn = QPushButton("登出")
        self.logout_btn.clicked.connect(self.logout)
        self.logout_btn.setEnabled(False)
        
        # 按钮布局
        btn_layout = QHBoxLayout()
        btn_layout.addWidget(self.login_btn)
        btn_layout.addWidget(self.logout_btn)
        
        # API操作组
        api_ops_group = QGroupBox("API操作")
        api_ops_layout = QVBoxLayout()
        
        # 测试请求按钮
        self.test_request_btn = QPushButton("发送测试请求")
        self.test_request_btn.clicked.connect(self.test_request)
        self.test_request_btn.setEnabled(False)
        
        # 请求结果显示
        self.result_text = QTextEdit()
        self.result_text.setReadOnly(True)
        
        api_ops_layout.addWidget(self.test_request_btn)
        api_ops_layout.addWidget(QLabel("请求结果:"))
        api_ops_layout.addWidget(self.result_text)
        
        # 组装布局
        config_group.setLayout(config_form)
        login_group.setLayout(login_form)
        api_ops_group.setLayout(api_ops_layout)
        
        api_layout.addWidget(config_group)
        api_layout.addWidget(save_config_btn)
        api_layout.addWidget(login_group)
        api_layout.addLayout(btn_layout)
        api_layout.addWidget(api_ops_group)
        
        self.tab_widget.addTab(api_tab, "API测试")
        
    def create_log_tab(self):
        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
        
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        
        # 清空日志按钮
        clear_log_btn = QPushButton("清空日志")
        clear_log_btn.clicked.connect(self.clear_log)
        
        log_layout.addWidget(clear_log_btn)
        log_layout.addWidget(self.log_text)
        
        self.tab_widget.addTab(log_tab, "日志")
        
    def save_api_config(self):
        # 保存API配置
        try:
            base_url = self.api_base_url_edit.text().strip()
            timeout = int(self.timeout_edit.text().strip())
            retry_count = int(self.retry_count_edit.text().strip())
            
            self.config_manager.set_config("api_base_url", base_url)
            self.config_manager.set_config("timeout", timeout)
            self.config_manager.set_config("retry_count", retry_count)
            
            # 更新API模块配置
            if hasattr(self, 'api_module'):
                self.api_module.update_config("api_base_url", base_url)
                self.api_module.update_config("timeout", timeout)
                self.api_module.update_config("retry_count", retry_count)
            
            self.log("API配置已保存")
        except ValueError:
            self.log("配置格式错误，请检查输入")
            
    def login(self):
        # 执行登录
        username = self.username_edit.text().strip()
        password = self.password_edit.text().strip()
        
        if not username or not password:
            self.log("用户名和密码不能为空")
            return
        
        self.log(f"正在登录用户: {username}")
        self.login_btn.setEnabled(False)
        
        # 调用API模块进行登录
        if hasattr(self, 'login_thread') and self.login_thread is None:
            self.login_thread = ApiLoginThread(username, password, self.config_manager.config)
            self.login_thread.login_success.connect(self.on_login_success)
            self.login_thread.login_failed.connect(self.on_login_failed)
            self.login_thread.status_changed.connect(self.on_status_changed)
            self.login_thread.start()
        elif hasattr(self, 'login_thread'):
            self.log("登录请求已在处理中，请等待...")
        else:
            self.log("API模块未初始化")
            self.login_btn.setEnabled(True)
            
    def logout(self):
        # 执行登出
        self.log("正在登出...")
        
        # 调用API模块进行登出
        if hasattr(self, 'api_manager'):
            result = self.api_manager.logout()
            if result:
                self.on_logout_success()
        else:
            self.log("API模块未初始化")
            
    def test_request(self):
        # 发送测试请求
        self.log("发送测试请求...")
        
        # 检查登录状态
        if hasattr(self, 'api_manager'):
            auth_info = self.api_manager.get_auth_info()
            if auth_info.get('is_valid'):
                # 使用API会话发送请求
                try:
                    # 这里可以根据实际API接口修改测试请求
                    url = f"{self.api_manager.base_url}/test"
                    headers = self.api_manager.set_headers()
                    response = self.api_manager.session.get(url, headers=headers, timeout=30)
                    
                    # 显示结果
                    if response.status_code == 200:
                        try:
                            result = response.json()
                            self.result_text.setText(json.dumps(result, ensure_ascii=False, indent=2))
                            self.log("测试请求成功")
                        except json.JSONDecodeError:
                            self.result_text.setText(response.text)
                            self.log("测试请求返回非JSON数据")
                    else:
                        self.result_text.setText(f"请求失败，状态码: {response.status_code}\n响应内容: {response.text}")
                        self.log(f"测试请求失败，状态码: {response.status_code}")
                except Exception as e:
                    self.result_text.setText(f"请求出错: {str(e)}")
                    self.log(f"测试请求失败: {str(e)}")
            else:
                self.log("请先登录")
        else:
            self.log("API模块未初始化")
            
    def on_login_success(self, auth_info):
        # 处理登录成功
        username = auth_info.get('user_info', {}).get('username', '用户')
        self.log(f"登录成功，欢迎 {username}")
        self.login_btn.setEnabled(False)
        self.logout_btn.setEnabled(True)
        self.test_request_btn.setEnabled(True)
        self.set_status("已登录")
        
        # 重置登录线程
        if hasattr(self, 'login_thread'):
            self.login_thread = None
        
    def on_login_failed(self, error_msg):
        # 处理登录失败
        self.log(f"登录失败: {error_msg}")
        self.login_btn.setEnabled(True)
        self.set_status("登录失败")
        
    def on_logout_success(self):
        # 处理登出成功
        self.log("登出成功")
        self.login_btn.setEnabled(True)
        self.logout_btn.setEnabled(False)
        self.test_request_btn.setEnabled(False)
        self.set_status("已登出")
        
    def log(self, message):
        # 记录日志
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        log_message = f"[{timestamp}] {message}\n"
        self.log_text.insertPlainText(log_message)
        self.log_text.verticalScrollBar().setValue(self.log_text.verticalScrollBar().maximum())
        
    def clear_log(self):
        # 清空日志
        self.log_text.clear()
        self.log("日志已清空")
        
    def set_status(self, status):
        # 设置状态栏信息
        self.status_label.setText(status)
        
    def set_progress(self, progress, description):
        # 设置进度（这里简化实现）
        self.log(f"进度: {progress}% - {description}")
        
    def on_status_changed(self, status):
        # 处理状态变化
        self.log(f"状态更新: {status}")
        self.set_status(status)
        
    def on_module_signal(self, sender_module, signal_name, data):
        # 处理模块间信号
        self.log(f"收到来自 {sender_module} 的信号: {signal_name}, 数据: {data}")
        
    def on_task_completed(self, task_id, success, message):
        # 处理任务完成
        status = "成功" if success else "失败"
        self.log(f"任务 {task_id} 已完成: {status} - {message}")

# 主程序入口
if __name__ == "__main__":
    # 确保中文显示正常
    font = {'family': 'SimHei'}
    
    # 创建应用程序
    app = QApplication(sys.argv)
    
    # 创建并显示主窗口
    window = MainWindow()
    window.show()
    
    # 运行应用程序
    sys.exit(app.exec_())