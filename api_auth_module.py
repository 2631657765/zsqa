import json
import time
import os
import json
import requests
import logging
from PyQt5.QtCore import QObject, pyqtSignal, QThread

# 初始化日志
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger('ApiAuthModule')

class ApiAuthManager(QObject):
    """API认证管理器，负责处理与后端API的认证交互"""
    
    # 信号定义
    auth_success = pyqtSignal(dict)  # 认证成功信号，传递认证信息
    auth_failed = pyqtSignal(str)    # 认证失败信号，传递错误信息
    status_changed = pyqtSignal(str) # 状态变化信号
    
    def __init__(self, config=None):
        """初始化API认证管理器"""
        super().__init__()
        self.config = config or {}
        # 修复API URL，从login_page_debug.html中发现正确的路径应该是https://oz.wayrine.cn
        self.base_url = self.config.get('api_base_url', 'https://oz.wayrine.cn')
        self.session = requests.Session()
        self.auth_token = None
        self.refresh_token = None
        self.token_expiry = 0
        self.user_info = None
        self.use_cookie_auth = False  # 添加cookie认证标志
        
        # 从配置或环境变量加载API信息
        self.load_api_config()
        
    def load_api_config(self):
        """加载API配置"""
        # 尝试从配置文件加载
        config_file = os.path.join(os.path.dirname(__file__), 'api_config.json')
        if os.path.exists(config_file):
            try:
                with open(config_file, 'r', encoding='utf-8') as f:
                    file_config = json.load(f)
                    self.config.update(file_config)
                    self.base_url = self.config.get('api_base_url', self.base_url)
            except Exception as e:
                print(f"加载API配置文件失败: {str(e)}")
        
        # 尝试从环境变量加载
        if 'API_BASE_URL' in os.environ:
            self.base_url = os.environ['API_BASE_URL']
    
    def save_auth_info(self):
        """保存认证信息到本地"""
        auth_info = {
            'auth_token': self.auth_token,
            'refresh_token': self.refresh_token,
            'token_expiry': self.token_expiry,
            'user_info': self.user_info
        }
        
        try:
            auth_file = os.path.join(os.path.dirname(__file__), 'auth_info.json')
            with open(auth_file, 'w', encoding='utf-8') as f:
                json.dump(auth_info, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"保存认证信息失败: {str(e)}")
            return False
    
    def load_auth_info(self):
        """从本地加载认证信息"""
        auth_file = os.path.join(os.path.dirname(__file__), 'auth_info.json')
        if os.path.exists(auth_file):
            try:
                with open(auth_file, 'r', encoding='utf-8') as f:
                    auth_info = json.load(f)
                    self.auth_token = auth_info.get('auth_token')
                    self.refresh_token = auth_info.get('refresh_token')
                    self.token_expiry = auth_info.get('token_expiry', 0)
                    self.user_info = auth_info.get('user_info')
                return True
            except Exception as e:
                print(f"加载认证信息失败: {str(e)}")
        return False
    
    def is_token_valid(self):
        """检查令牌是否有效"""
        # 如果没有令牌但有cookie会话，也认为有效
        if self.use_cookie_auth:
            return True
            
        # 常规令牌验证逻辑
        if not self.auth_token:
            return False
        
        # 检查是否过期（提前60秒刷新）
        if time.time() > self.token_expiry - 60:
            return False
        
        return True
    
    def set_headers(self, headers=None):
        """设置请求头"""
        default_headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }
        
        if self.auth_token:
            default_headers['Authorization'] = f'Bearer {self.auth_token}'
        
        if headers:
            default_headers.update(headers)
        
        return default_headers
        
    def get_auth_headers(self):
        """获取包含认证信息的请求头，专为自动上品模块使用"""
        # 如果有有效的令牌，返回带认证头的请求头
        if self.is_token_valid() and self.auth_token:
            return {
                'Authorization': f'Bearer {self.auth_token}',
                'Accept': 'application/json'
            }
        
        # 如果没有有效令牌但有会话cookie，返回基本请求头
        return {
            'Accept': 'application/json'
        }
    
    def login(self, username, password, verify_code=None):
        """执行登录操作"""
        try:
            self.status_changed.emit("正在进行API登录...")
            
            # 构建登录请求 - 修复URL路径大小写，正确路径应该是Login
            login_url = f"{self.base_url}/Login"
            payload = {
                'username': username,
                'password': password
            }
            
            # 如果提供了验证码，则添加到请求中 - 修复参数名，从login_page_debug.html中发现正确参数名应为verify
            if verify_code:
                payload['verify'] = verify_code
                self.status_changed.emit(f"使用验证码 {verify_code} 进行登录")
            else:
                self.status_changed.emit("登录请求未包含验证码")
            
            logger.info(f"发送登录请求到: {login_url}")
            # 优化日志格式，更准确地反映实际的payload构造
            payload_log = {'username': username, 'password': '***'}
            if verify_code:
                payload_log['verify'] = verify_code
            logger.info(f"登录请求参数: {payload_log}")
            logger.info(f"API基础URL: {self.base_url}")
    
            # 发送登录请求
            response = self.session.post(
                login_url,
                json=payload,
                headers=self.set_headers(),
                timeout=30
            )
    
            # 检查响应
            if response.status_code == 200:
                data = response.json()
                # 支持三种响应格式：1. success=True/False + message 2. status=200/其他 + msg 3. code=1表示成功
                if data.get('success') or 'token' in data or data.get('status') == 200 or data.get('code') == 1:
                    # 提取认证信息
                    self.auth_token = data.get('token') or data.get('auth_token')
                    if self.auth_token:
                        self.refresh_token = data.get('refresh_token')
                        self.token_expiry = time.time() + (data.get('expires_in', 3600) - 60)  # 提前60秒过期
                        self.user_info = data.get('user_info') or {}
                        
                        # 保存认证信息
                        self.save_auth_info()
                        
                        # 准备返回的认证信息
                        auth_info = {
                            'token': self.auth_token,
                            'refresh_token': self.refresh_token,
                            'user_info': self.user_info,
                            'login_time': time.time()
                        }
                        
                        self.status_changed.emit(f"登录成功，欢迎 {self.user_info.get('username', username)}")
                        self.auth_success.emit(auth_info)
                        return True
                    else:
                        # 记录完整的响应数据，以便调试
                        logger.debug(f"登录成功但未获取到令牌，完整响应数据: {data}")
                        error_msg = "登录成功但未获取到令牌 - 可能使用cookie维持会话"
                        
                        # 检查是否有返回重定向URL或其他成功标识
                        if data.get('url') or data.get('redirect') or data.get('success') is True:
                            # 即使没有令牌，也可能已经通过cookie登录成功
                            logger.info(f"检测到登录成功标识，尝试通过cookie维持会话。响应数据: {data}")
                            
                            # 准备返回的认证信息（不含令牌）
                            auth_info = {
                                'token': None,
                                'login_time': time.time(),
                                'response_data': data,
                                'use_cookie_auth': True
                            }
                            
                            self.status_changed.emit(f"登录成功，通过cookie维持会话")
                            self.auth_success.emit(auth_info)
                            return True
                        
                        self.auth_failed.emit(error_msg)
                        self.status_changed.emit(error_msg)
                        return False
                else:
                    # 记录完整的响应数据，以便调试
                    logger.debug(f"登录失败，完整响应数据: {data}")
                    # 根据响应格式获取错误信息
                    error_msg = data.get('message', data.get('msg', '登录失败，未知错误'))
                    # 添加更详细的错误信息
                    error_msg = f"{error_msg} - 服务器返回: {json.dumps(data, ensure_ascii=False)}"
                    self.auth_failed.emit(error_msg)
                    self.status_changed.emit(f"登录失败: {error_msg}")
                    return False
            else:
                # 记录完整的响应数据，包括状态码和内容
                try:
                    response_content = response.text
                    logger.debug(f"登录请求失败，状态码: {response.status_code}，响应内容: {response_content}")
                    error_msg = f"登录请求失败，状态码: {response.status_code} - 响应: {response_content}"
                except Exception as e:
                    error_msg = f"登录请求失败，状态码: {response.status_code}，解析响应时出错: {str(e)}"
                
                self.auth_failed.emit(error_msg)
                self.status_changed.emit(error_msg)
                return False
        except requests.RequestException as e:
            error_msg = f"网络错误: {str(e)}"
            self.auth_failed.emit(error_msg)
            self.status_changed.emit(error_msg)
            return False
        except Exception as e:
            error_msg = f"登录过程异常: {str(e)}"
            self.auth_failed.emit(error_msg)
            self.status_changed.emit(error_msg)
            return False
    
    def refresh_auth_token(self):
        """刷新认证令牌"""
        # 检查是否使用cookie认证模式
        if hasattr(self, 'use_cookie_auth') and self.use_cookie_auth:
            self.status_changed.emit("使用cookie认证模式，跳过令牌刷新")
            # 对于cookie认证模式，我们可以尝试访问一个不需要认证的API端点来验证会话
            try:
                # 尝试访问一个简单的API端点来验证会话是否仍然有效
                test_url = f"{self.base_url}/api/ping"  # 假设的测试端点
                response = self.session.get(test_url, timeout=10)
                if response.status_code == 200:
                    self.status_changed.emit("Cookie会话验证成功")
                    return True
                else:
                    self.status_changed.emit(f"Cookie会话已失效，状态码: {response.status_code}")
                    # 清除cookie认证标志，以便重新登录
                    self.use_cookie_auth = False
                    return False
            except Exception as e:
                self.status_changed.emit(f"验证Cookie会话时出错: {str(e)}")
                return False
        
        # 常规令牌刷新逻辑
        if not self.refresh_token:
            self.status_changed.emit("没有可用的刷新令牌")
            return False
        
        try:
            self.status_changed.emit("正在刷新认证令牌...")
            
            # 构建刷新请求
            refresh_url = f"{self.base_url}/refresh"
            payload = {
                'refresh_token': self.refresh_token
            }
            
            # 发送刷新请求
            response = self.session.post(
                refresh_url,
                json=payload,
                headers=self.set_headers(),
                timeout=30
            )
            
            # 检查响应
            if response.status_code == 200:
                data = response.json()
                if data.get('success') or 'token' in data:
                    # 更新认证信息
                    self.auth_token = data.get('token') or data.get('auth_token')
                    self.refresh_token = data.get('refresh_token', self.refresh_token)  # 如果没有新的刷新令牌，保留旧的
                    self.token_expiry = time.time() + (data.get('expires_in', 3600) - 60)
                    
                    # 保存更新后的认证信息
                    self.save_auth_info()
                    
                    self.status_changed.emit("认证令牌刷新成功")
                    return True
                else:
                    error_msg = data.get('message', '刷新令牌失败')
                    self.status_changed.emit(f"刷新令牌失败: {error_msg}")
                    return False
            else:
                error_msg = f"刷新请求失败，状态码: {response.status_code}"
                self.status_changed.emit(error_msg)
                return False
        except Exception as e:
            error_msg = f"刷新令牌时发生错误: {str(e)}"
            self.status_changed.emit(error_msg)
            return False
    
    def logout(self):
        """执行登出操作"""
        try:
            if self.auth_token:
                self.status_changed.emit("正在执行登出...")
                
                # 构建登出请求
                logout_url = f"{self.base_url}/logout"
                
                # 发送登出请求
                response = self.session.post(
                    logout_url,
                    headers=self.set_headers(),
                    timeout=30
                )
                
                # 无论成功与否，清除本地认证信息
                self.clear_auth_info()
                
                if response.status_code == 200:
                    self.status_changed.emit("登出成功")
                    return True
                else:
                    self.status_changed.emit(f"登出请求失败，但已清除本地认证信息")
                    return True  # 即使请求失败，也认为登出成功
            else:
                # 没有认证令牌，直接清除本地信息
                self.clear_auth_info()
                self.status_changed.emit("未登录状态")
                return True
        except Exception as e:
            # 发生错误时，仍然清除本地认证信息
            self.clear_auth_info()
            self.status_changed.emit(f"登出时发生错误: {str(e)}")
            return False
    
    def clear_auth_info(self):
        """清除认证信息"""
        self.auth_token = None
        self.refresh_token = None
        self.token_expiry = 0
        self.user_info = None
        
        # 删除本地保存的认证信息
        auth_file = os.path.join(os.path.dirname(__file__), 'auth_info.json')
        if os.path.exists(auth_file):
            try:
                os.remove(auth_file)
            except:
                pass
    
    def get_auth_info(self):
        """获取认证信息"""
        return {
            'auth_token': self.auth_token,
            'refresh_token': self.refresh_token,
            'token_expiry': self.token_expiry,
            'user_info': self.user_info,
            'is_valid': self.is_token_valid()
        }

class ApiLoginThread(QThread):
    """API登录线程，用于异步执行登录操作"""
    
    login_success = pyqtSignal(dict)
    login_failed = pyqtSignal(str)
    status_changed = pyqtSignal(str)
    
    def __init__(self, username, password, verify_code=None, config=None):
        super().__init__()
        self.username = username
        self.password = password
        self.verify_code = verify_code
        self.config = config or {}
        
    def run(self):
        """线程运行方法"""
        try:
            # 创建API认证管理器
            auth_manager = ApiAuthManager(self.config)
            
            # 连接信号
            auth_manager.auth_success.connect(self.login_success.emit)
            auth_manager.auth_failed.connect(self.login_failed.emit)
            auth_manager.status_changed.connect(self.status_changed.emit)
            
            # 执行登录
            auth_manager.login(self.username, self.password, self.verify_code)
        except Exception as e:
            self.login_failed.emit(f"登录线程异常: {str(e)}")

# 示例用法
if __name__ == '__main__':
    import sys
    from PyQt5.QtWidgets import QApplication, QWidget, QVBoxLayout, QLabel, QLineEdit, QPushButton
    
    class ApiLoginTest(QWidget):
        def __init__(self):
            super().__init__()
            self.init_ui()
        
        def init_ui(self):
            self.setWindowTitle('API登录测试')
            self.setGeometry(100, 100, 400, 300)
            
            layout = QVBoxLayout()
            
            self.username_edit = QLineEdit(self)
            self.username_edit.setPlaceholderText('用户名')
            layout.addWidget(self.username_edit)
            
            self.password_edit = QLineEdit(self)
            self.password_edit.setPlaceholderText('密码')
            self.password_edit.setEchoMode(QLineEdit.Password)
            layout.addWidget(self.password_edit)
            
            self.login_btn = QPushButton('登录', self)
            self.login_btn.clicked.connect(self.on_login)
            layout.addWidget(self.login_btn)
            
            self.status_label = QLabel('等待登录...', self)
            layout.addWidget(self.status_label)
            
            self.auth_info_label = QLabel('', self)
            layout.addWidget(self.auth_info_label)
            
            self.setLayout(layout)
        
        def on_login(self):
            username = self.username_edit.text()
            password = self.password_edit.text()
            
            if not username or not password:
                self.status_label.setText('用户名和密码不能为空')
                return
            
            # 创建并启动登录线程
            self.login_thread = ApiLoginThread(username, password)
            self.login_thread.login_success.connect(self.on_login_success)
            self.login_thread.login_failed.connect(self.on_login_failed)
            self.login_thread.status_changed.connect(self.on_status_changed)
            self.login_thread.start()
        
        def on_login_success(self, auth_info):
            self.status_label.setText('登录成功!')
            self.auth_info_label.setText(f"已获取令牌: {auth_info.get('token')[:20]}...")
        
        def on_login_failed(self, error_msg):
            self.status_label.setText(f'登录失败: {error_msg}')
        
        def on_status_changed(self, status):
            self.status_label.setText(status)
    
    app = QApplication(sys.argv)
    window = ApiLoginTest()
    window.show()
    sys.exit(app.exec_())