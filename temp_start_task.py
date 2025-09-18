def start_task(self):
        """启动自动上品任务（使用Playwright实现）"""
        # 检查Playwright上传器是否初始化成功
        if not self.product_uploader:
            QMessageBox.warning(self, "初始化失败", "Playwright上传器未初始化成功，无法启动上品任务")
            return
            
        if self.is_running:
            self.log("自动上品任务已在运行中")
            return
            
        # 使用模块间通信机制检查登录状态
        login_module = self.main_window.module_manager.get_module("LoginModule")
        
        # 优先使用本地存储的登录状态
        if not self.login_state or not self.cookies or not self.user_data_dir:
            self.log("本地登录状态不完整，尝试获取最新登录状态")
            
            # 如果本地状态不完整，回退到直接检查登录模块
            if login_module and not login_module.is_authenticated():
                self.log("检测到登录状态已失效，触发重新登录流程")
                reply = QMessageBox.question(
                    self, "登录超时/未登录", 
                    "您的登录已超时，是否重新登录？",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
                )
                
                if reply == QMessageBox.Yes:
                    # 重置登录状态并触发登录
                    login_module.restart_login()
                    return
            
            # 如果用户取消重新登录或没有登录模块，显示未登录提示
            QMessageBox.warning(self, "未登录", "请先完成登录流程")
            self.log("未找到有效的登录状态")
            return
        
        # 检查文件夹配置
        stock_folder = self.stock_folder_edit.text()
        supplement_folder = self.supplement_folder_edit.text()
        processed_folder = self.processed_folder_edit.text()
        
        if not all([stock_folder, supplement_folder, processed_folder]) or not os.path.exists(stock_folder):
            QMessageBox.warning(self, "路径错误", "请设置有效的文件夹配置")
            return
        
        # 更新配置并通知变更
        changed_config = {}
        
        batch_size = self.batch_size_spin.value()
        if batch_size != self.config.get("batch_size"):
            self.config["batch_size"] = batch_size
            changed_config["batch_size"] = batch_size
            
        products_per_hour = self.products_per_hour_spin.value()
        if products_per_hour != self.config.get("products_per_hour"):
            self.config["products_per_hour"] = products_per_hour
            changed_config["products_per_hour"] = products_per_hour
            
        # 更新文件夹配置
        self.config["stock_folder"] = stock_folder
        self.config["supplement_folder"] = supplement_folder
        self.config["processed_folder"] = processed_folder
        
        # 通知配置变更
        if changed_config:
            self.main_window.config_manager.notify_config_change(
                'ProductUploadModule', changed_config
            )
        
        self.is_running = True
        self.update_ui_state(False)
        self.log("开始自动上品任务（使用Playwright实现）")
        
        # 获取分组信息
        groups = self.group_files_by_license()
        if not groups:
            self.is_running = False
            self.update_ui_state(True)
            return
            
        # 设置上传器参数，包含登录信息
        uploader_config = {
            'stock_folder': stock_folder,
            'supplement_folder': supplement_folder,
            'processed_folder': processed_folder,
            'batch_size': batch_size,
            'products_per_hour': products_per_hour,
            'retry_count': self.retry_spin.value(),
            'cookies': self.cookies,
            'user_data_dir': self.user_data_dir
        }
        
        # 创建一个专门的线程来运行异步上传任务
        class AsyncUploadThread(QThread):
            def __init__(self, uploader, groups, config):
                super().__init__()
                self.uploader = uploader
                self.groups = groups
                self.config = config
                
            def run(self):
                # 运行异步上传任务
                try:
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    # 正确传递参数给start_upload方法
                    loop.run_until_complete(
                        self.uploader.start_upload(
                            groups=self.groups,
                            config={
                                'stock_folder': self.config.get('stock_folder'),
                                'supplement_folder': self.config.get('supplement_folder'),
                                'processed_folder': self.config.get('processed_folder'),
                                'batch_size': self.config.get('batch_size'),
                                'products_per_hour': self.config.get('products_per_hour'),
                                'retry_count': self.config.get('retry_count'),
                                'cookies': self.config.get('cookies'),
                                'user_data_dir': self.config.get('user_data_dir')
                            }
                        )
                    )
                    loop.close()
                except Exception as e:
                    if hasattr(self.uploader, 'log_signal'):
                        self.uploader.log_signal.emit(f"上传任务执行异常: {str(e)}")
                    # 发射完成信号以更新UI状态
                    if hasattr(self.uploader, 'upload_finished'):
                        self.uploader.upload_finished.emit()
        
        # 启动上传任务
        try:
            # 连接上传完成信号
            if hasattr(self.product_uploader, 'upload_finished'):
                self.product_uploader.upload_finished.connect(self.on_upload_finished)
            
            # 创建并启动线程
            self.upload_thread = AsyncUploadThread(self.product_uploader, groups, uploader_config)
            self.upload_thread.start()
        except Exception as e:
            self.log(f"启动上传任务失败: {str(e)}")
            self.is_running = False
            self.update_ui_state(True)