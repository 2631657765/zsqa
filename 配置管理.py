import json
import os
import json
import threading
from PyQt5.QtCore import QObject, pyqtSignal

class ConfigManager(QObject):
    """统一配置管理系统，负责集中管理所有模块的配置"""
    # 配置变更信号，当配置被修改时发出
    config_changed = pyqtSignal(str, dict)  # 参数: 模块名, 变更的配置项
    
    def __init__(self, config_file_path='config.json'):
        super().__init__()
        self.config_file = config_file_path
        self._config = {}
        self._lock = threading.RLock()  # 可重入锁，支持线程安全
        self._module_configs = {}  # 存储各模块的配置引用
        
        # 初始化配置
        self.load_config()
        
    def load_config(self):
        """从文件加载配置"""
        with self._lock:
            try:
                if os.path.exists(self.config_file):
                    with open(self.config_file, 'r', encoding='utf-8') as f:
                        self._config = json.load(f)
                    print(f"配置文件 {self.config_file} 加载成功")
                else:
                    # 如果文件不存在，创建默认配置
                    self._config = self._create_default_config()
                    self.save_config()
                    print(f"配置文件 {self.config_file} 不存在，已创建默认配置")
            except Exception as e:
                print(f"加载配置文件时出错: {str(e)}")
                # 加载失败时使用默认配置
                self._config = self._create_default_config()
    
    def _create_default_config(self):
        """创建默认配置"""
        return {
            'main': {
                'save_on_exit': False,
                'remote_debugging_port': 9222,
                'headless_mode': False,
                'base_folder': os.path.join(os.path.dirname(os.path.abspath(__file__)), '自动上品'),
                'log_level': 'INFO'
            },
            'login': {
                'username': '',
                'password': '',  # 注意：实际使用中应考虑加密存储
                'auto_login': False,
                'remember_password': False,
                'browser_position': 'center'
            },

            'product_upload': {
                'sku_folder': '商品库存',
                'supplement_folder': '商品补充',
                'translation_folder': '翻译结果',
                'upload_hours': [9, 10, 11, 14, 15, 16],
                'max_uploads_per_store': 100,
                'default_store': ''
            },
            'image_translation': {
                'easyocr_lang': 'ch_sim',
                'translation_api_key': '',
                'enable_ocr': True
            }
        }
    
    def save_config(self):
        """保存配置到文件"""
        with self._lock:
            try:
                # 确保配置文件所在目录存在
                os.makedirs(os.path.dirname(os.path.abspath(self.config_file)), exist_ok=True)
                
                with open(self.config_file, 'w', encoding='utf-8') as f:
                    json.dump(self._config, f, ensure_ascii=False, indent=2)
                print(f"配置已保存到 {self.config_file}")
                return True
            except Exception as e:
                print(f"保存配置文件时出错: {str(e)}")
                return False
    
    def get_config(self, module_name=None, key=None, default=None):
        """
        获取配置项
        module_name: 模块名称，如'main', 'login'等
        key: 配置项名称
        default: 默认值
        """
        with self._lock:
            # 如果未指定模块名，返回所有配置
            if module_name is None:
                return self._config.copy()
                
            # 如果模块配置不存在，返回默认值或空字典
            if module_name not in self._config:
                return default if key is not None else {}
                
            module_config = self._config[module_name]
            
            # 如果指定了key，返回特定配置项
            if key is not None:
                return module_config.get(key, default)
            
            # 返回整个模块的配置副本
            return module_config.copy()
    
    def set_config(self, module_name, key, value):
        """
        设置配置项
        module_name: 模块名称
        key: 配置项名称
        value: 配置项值
        """
        with self._lock:
            # 确保模块配置存在
            if module_name not in self._config:
                self._config[module_name] = {}
                
            old_value = self._config[module_name].get(key)
            
            # 只有当值发生变化时才更新并发出信号
            if old_value != value:
                self._config[module_name][key] = value
                
                # 发出配置变更信号
                self.config_changed.emit(module_name, {key: value})
                
                # 如果该模块已注册配置引用，同步更新
                if module_name in self._module_configs:
                    self._module_configs[module_name][key] = value
                    
                return True
            
            return False
    
    def set_configs(self, module_name, config_dict):
        """
        批量设置配置项
        module_name: 模块名称
        config_dict: 配置字典
        """
        with self._lock:
            # 确保模块配置存在
            if module_name not in self._config:
                self._config[module_name] = {}
                
            changed = False
            changed_items = {}
            
            # 更新配置项
            for key, value in config_dict.items():
                old_value = self._config[module_name].get(key)
                if old_value != value:
                    self._config[module_name][key] = value
                    changed_items[key] = value
                    changed = True
                    
            # 如果有变更，发出信号
            if changed:
                self.config_changed.emit(module_name, changed_items)
                
                # 如果该模块已注册配置引用，同步更新
                if module_name in self._module_configs:
                    self._module_configs[module_name].update(changed_items)
                    
            return changed
    
    def register_module_config(self, module_name, config_ref):
        """
        注册模块配置引用，用于自动同步配置变更
        module_name: 模块名称
        config_ref: 模块的配置字典引用
        """
        with self._lock:
            self._module_configs[module_name] = config_ref
            
            # 初始同步配置
            if module_name in self._config:
                config_ref.update(self._config[module_name])
                
    def unregister_module_config(self, module_name):
        """
        取消注册模块配置引用
        module_name: 模块名称
        """
        with self._lock:
            if module_name in self._module_configs:
                del self._module_configs[module_name]
                
    def get_module_config(self, module_name, default=None):
        """
        获取指定模块的配置（为了兼容旧代码）
        module_name: 模块名称
        default: 默认值
        """
        return self.get_config(module_name, default=default)
        
    def on_config_changed(self, key, value):
        """
        处理配置变更（为了兼容模块基类中的信号连接）
        key: 配置键
        value: 配置值
        """
        # 假设这是来自某个模块的配置变更
        # 由于模块基类中的信号是(self.config_changed.emit(key, value))
        # 我们需要推断模块名称，但这里简单处理
        # 实际上应该有一个映射来知道哪个键属于哪个模块
        module_name = 'main'  # 默认假设是main模块
        self.set_config(module_name, key, value)
        
    def notify_config_change(self, module_name, changed_items):
        """
        通知配置变更（为了兼容主界面中的调用）
        module_name: 模块名称
        changed_items: 变更的配置项字典
        """
        self.set_configs(module_name, changed_items)
        
    def set_module_config(self, module_name, config_dict):
        """
        设置模块配置（为了兼容登录模块中的调用）
        module_name: 模块名称
        config_dict: 配置字典
        """
        self.set_configs(module_name, config_dict)
        
    def on_module_config_changed(self, module_name, config_dict):
        """
        处理模块配置变更（为了兼容旧代码，处理不同类型的输入）
        module_name: 模块名称
        config_dict: 配置字典或其他类型
        """
        # 处理不同类型的输入
        if isinstance(config_dict, dict):
            self.set_configs(module_name, config_dict)
        elif isinstance(config_dict, str):
            # 如果是字符串，可能是单个配置项的键
            # 这里简单处理，实际应该有更复杂的逻辑
            pass  # 暂时忽略，避免错误
        else:
            # 其他类型，记录警告
            print(f"警告: on_module_config_changed 收到非字典类型参数: {type(config_dict)}")
        
    def import_old_configs(self, old_config_files=None):
        """
        从旧的配置文件导入配置
        old_config_files: 旧配置文件路径列表
        """
        if old_config_files is None:
            old_config_files = [
                'config.ini',
                'login_config.json'
            ]
            
        imported = False
            
        # 处理login_config.json
        if 'login_config.json' in old_config_files and os.path.exists('login_config.json'):
            try:
                with open('login_config.json', 'r', encoding='utf-8') as f:
                    login_config = json.load(f)
                    
                # 映射旧配置到新配置结构
                new_login_config = {
                    'username': login_config.get('username', ''),
                    'password': login_config.get('password', ''),
                    'auto_login': login_config.get('auto_login', False),
                    'remember_password': login_config.get('remember_password', False),
                    'browser_position': login_config.get('browser_position', 'center'),
                    'show_remote_view': login_config.get('show_remote_view', False)
                }
                
                self.set_configs('login', new_login_config)
                imported = True
                print("从login_config.json导入配置成功")
            except Exception as e:
                print(f"从login_config.json导入配置时出错: {str(e)}")
                
        # 可以在这里添加处理其他旧配置文件的逻辑
        # ...
        
        if imported:
            self.save_config()
            
        return imported

# 创建全局配置管理器实例，使用config.ini作为配置文件
global_config_manager = ConfigManager(config_file_path='config.ini')