import shutil
import time
import re
from datetime import datetime
from collections import defaultdict
import asyncio
import os

# 使用Playwright替代Selenium
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError

class ProductUploaderPlaywright:
    def __init__(self):
        # 基础目录配置（与原路径保持一致，避免路径错误）
        self.base_folder = r"C:\Users\Administrator\Desktop\自动上品"
        self.config = {
            "supplement_folder": os.path.join(self.base_folder, "商品补充"),
            "stock_folder": os.path.join(self.base_folder, "商品库存", "执照库存"),
            "processed_folder": os.path.join(self.base_folder, "商品补充", "已处理"),
            "log_folder": os.path.join(self.base_folder, "商品库存", "日志"),
            "uploaded_sku_folder": os.path.join(self.base_folder, "商品库存", "执照库存", "已上传SKU"),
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
                # 基础登录元素（保留原配置）
                "login_username": "//input[@name='username' or @id='username']",
                "login_password": "//input[@name='password' or @id='password']",
                "login_verify_code": "//input[@name='verify_code' or @id='verify_code']",
                "login_button": "//button[contains(text(),'登录') or @type='submit']",
                "login_success_indicator": "//*[contains(text(),'欢迎回来') or @id='user_info']",
                # 上传操作元素（保留原配置）
                "upload_button_first": "//*[@id='side-menu']/li[6]/a/span[1]",
                "upload_button_second": "//*[@id='side-menu']/li[6]/ul/li[1]/a/span",
                "target_iframe": "//div[@id='content-main']/iframe[2]",
                "inner_iframe_xpath": "//div[@class='layui-layer-content']/iframe",
                "add_button": "//*[contains(@id,'add')]/i",  # 优化add按钮定位，增加容错
                "shop_select": "//select[@id='appid']",
                "product_id": "//*[@id='skulist']",
                "submit_button": "//*[@id='ensure']",
                "submit_button_icon": "//*[@id='ensure']/i",
                # 错误消息（保留原配置）
                "error_message": "//*[contains(text(),'错误') or contains(text(),'失败') or contains(text(),'异常')]",
                "timeout_close_button": "//*[@id='layui-layer1']/span/a[3]",
                "loading_indicator": "//*[contains(@class, 'loading') or contains(@class, 'layui-anim')]",
                # 成功弹窗相关元素
                "success_script_element": "/html/body/script[2]",  # 成功弹窗对应的script标签
                "success_message_keywords": ["上传成功", "处理成功", "success"]  # 成功消息关键词
            }
        }
        
        # 稳定性配置（延长等待时间，适配慢响应）
        self.retry_attempts = 5
        self.products_per_shop_per_hour = 5  # 每个店铺每小时可上传商品数量限制
        self.page_load_timeout = 90  # 延长页面加载超时
        self.element_timeout = 30    # 延长元素查找超时
        self.batch_submit_timeout = 60  # 提交后等待超时（足够检测script标签）
        self.post_submit_stabilization_time = 5
        self.is_running = False  # 防止任务并发
        
        # 店铺限额文件路径
        self.shop_quota_file = os.path.join(self.base_folder, "商品库存", "店铺限额", "店铺限额汇总.txt")
        
        # 初始化
        self.init_folders()
        self.playwright = None
        self.browser = None
        self.page = None
        self.log("系统初始化完成，等待运行...")

    def init_folders(self):
        """创建所有必要文件夹（含已上传SKU文件夹）"""
        try:
            required_folders = [
                self.config["supplement_folder"],
                self.config["stock_folder"],
                self.config["processed_folder"],
                self.config["log_folder"],
                self.config["uploaded_sku_folder"]
            ]
            
            for folder in required_folders:
                if not os.path.exists(folder):
                    os.makedirs(folder, exist_ok=True)
                    self.log(f"已创建文件夹: {folder}")
                else:
                    self.log(f"文件夹已存在: {folder}")
                    
        except PermissionError:
            error_msg = f"权限不足，无法创建文件夹。请检查'{self.base_folder}'的读写权限。"
            self.log(error_msg)
            raise Exception(error_msg)
        except Exception as e:
            error_msg = f"初始化文件夹失败: {str(e)}"
            self.log(error_msg)
            raise Exception(error_msg)

    def log(self, message):
        """记录日志到文件和控制台（含详细时间戳）"""
        try:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]  # 毫秒级时间戳
            log_entry = f"[{timestamp}] {message}\n"
            
            if not os.path.exists(self.config["log_folder"]):
                os.makedirs(self.config["log_folder"], exist_ok=True)
                
            log_file = os.path.join(self.config["log_folder"], "upload_log.txt")
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(log_entry)
            print(log_entry.strip())
        except Exception as e:
            print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 日志记录失败: {str(e)}")
            print(f"原始消息: {message}")

    async def init_browser(self):
        """初始化浏览器（使用Playwright替代Selenium）"""
        if self.browser:
            try:
                await self.browser.close()
                self.log("已关闭现有浏览器进程")
            except Exception as e:
                self.log(f"关闭浏览器失败: {str(e)}")

        try:
            # 启动Playwright
            self.playwright = await async_playwright().start()
            
            # 配置浏览器参数
            browser_type = self.playwright.chromium
            browser_args = [
                "--start-maximized",
                "--disable-blink-features=AutomationControlled",
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ]
            
            # 设置用户数据目录
            user_data_dir = os.path.join(self.base_folder, "EdgeProfile")
            if not os.path.exists(user_data_dir):
                os.makedirs(user_data_dir, exist_ok=True)
            
            # 使用launch_persistent_context替代launch+new_context的组合
            self.context = await browser_type.launch_persistent_context(
                user_data_dir=user_data_dir,
                headless=self.config["headless_mode"],
                args=browser_args,
                viewport=None,  # 使用默认视口
                timeout=self.page_load_timeout * 1000
            )
            self.browser = self.context.browser()
            self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
            
            # 设置超时
            await self.page.set_default_navigation_timeout(self.page_load_timeout * 1000)
            await self.page.set_default_timeout(self.element_timeout * 1000)
            
            # 隐藏自动化标识（避免网站反爬拦截）
            await self.page.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', {get: () => undefined})
            """)
            
            self.log("浏览器启动成功，请在该窗口中完成登录")
            return True
        except Exception as e:
            self.log(f"浏览器初始化失败: {str(e)}")
            return False

    async def wait_for_manual_login(self):
        """等待手动登录（使用Playwright替代Selenium）"""
        if not self.page:
            self.log("浏览器未初始化，无法进行登录")
            return False

        start_time = time.time()
        self.log("="*60)
        self.log(f"请在{self.config['manual_login_timeout']//60}分钟内完成登录:")
        self.log("1. 输入用户名、密码和验证码")
        self.log("2. 按Enter键或点击登录按钮提交")
        self.log("="*60)

        try:
            await self.page.goto(self.config["backend_url"])
            await self.page.wait_for_timeout(3000)  # 延长页面加载等待
        except Exception as e:
            self.log(f"打开登录页面失败: {str(e)}，请手动访问该地址: {self.config['backend_url']}")

        check_interval = self.config["normal_check_interval"]
        while time.time() - start_time < self.config["manual_login_timeout"]:
            remaining_time = int(self.config["manual_login_timeout"] - (time.time() - start_time))
            
            try:
                # 检测登录成功标识（优先检测上传按钮，避免登录后跳转延迟）
                for indicator in [
                    self.config["xpaths"]["login_success_indicator"],
                    self.config["xpaths"]["upload_button_first"]
                ]:
                    try:
                        await self.page.wait_for_selector(indicator, state="visible", timeout=1000)
                        self.log("✅ 检测到登录成功！")
                        return True
                    except PlaywrightTimeoutError:
                        continue

                # 提示剩余时间
                if check_interval == self.config["normal_check_interval"]:
                    self.log(f"等待登录中... 剩余时间: {remaining_time//60}分{remaining_time%60}秒")

            except Exception as e:
                self.log(f"登录检测出错: {str(e)}，继续等待...")

            await self.page.wait_for_timeout(check_interval * 1000)

        self.log(f"登录超时（超过{self.config['manual_login_timeout']//60}分钟）")
        return False

    async def login_backend(self):
        """登录后端（增加重连逻辑）"""
        if not self.page:
            self.log("浏览器未初始化，尝试重新启动...")
            if not await self.init_browser():
                self.log("无法启动浏览器，终止上传")
                return False

        # 先检查是否已登录
        try:
            await self.page.wait_for_selector(self.config["xpaths"]["login_success_indicator"], state="visible", timeout=2000)
            self.log("已处于登录状态")
            return True
        except PlaywrightTimeoutError:
            pass

        # 尝试重新登录
        login_success = await self.wait_for_manual_login()
        if not login_success:
            # 登录失败后重试一次浏览器初始化
            self.log("登录失败，尝试重新启动浏览器后重试...")
            if await self.init_browser():
                login_success = await self.wait_for_manual_login()
        return login_success

    def read_skus_from_file(self, file_path):
        """尝试多种编码读取SKU文件（解决中文乱码问题）"""
        encodings = ['utf-8', 'gbk', 'gb2312', 'utf-16']
        for encoding in encodings:
            try:
                with open(file_path, "r", encoding=encoding) as f:
                    skus = [line.strip() for line in f if line.strip()]
                if skus:
                    self.log(f"成功读取文件'{os.path.basename(file_path)}'（编码: {encoding}），共{len(skus)}个SKU")
                    return skus
            except UnicodeDecodeError:
                continue
            except Exception as e:
                self.log(f"读取文件'{os.path.basename(file_path)}'（编码: {encoding}）失败: {str(e)}")
        self.log(f"无法解码文件: {file_path}，尝试了所有支持的编码")
        return []

    def merge_supplement_files(self):
        """合并补充文件（防止并发）"""
        if self.is_running:
            self.log("上一个任务尚未完成，跳过本次合并")
            return
        
        self.is_running = True
        try:
            self.log("开始合并补充文件到库存文件")
            if not os.path.exists(self.config["supplement_folder"]):
                self.log(f"补充文件夹不存在: {self.config['supplement_folder']}")
                return

            # 获取所有执照文件夹
            license_folders = [
                f for f in os.listdir(self.config["stock_folder"])
                if os.path.isdir(os.path.join(self.config["stock_folder"], f))
            ]
            if not license_folders:
                self.log("商品库存文件夹下无执照子文件夹，无法合并补充文件")
                return

            # 处理每个补充文件
            for supplement_filename in os.listdir(self.config["supplement_folder"]):
                if not (supplement_filename.endswith(".txt") and not supplement_filename.startswith("~$")):
                    continue  # 只处理txt文件
                
                supplement_path = os.path.join(self.config["supplement_folder"], supplement_filename)
                if not os.path.isfile(supplement_path):
                    continue

                # 匹配对应的执照文件夹
                license_match = None
                for license_folder in license_folders:
                    if license_folder in supplement_filename:
                        license_match = license_folder
                        break
                if not license_match:
                    self.log(f"补充文件'{supplement_filename}'无匹配的执照文件夹，跳过")
                    continue

                # 找到库存文件
                license_folder_path = os.path.join(self.config["stock_folder"], license_match)
                stock_txt_files = [
                    f for f in os.listdir(license_folder_path)
                    if f.endswith(".txt") and not f.startswith("~$") and os.path.isfile(os.path.join(license_folder_path, f))
                ]
                if not stock_txt_files:
                    self.log(f"执照文件夹'{license_match}'下无库存txt文件，无法合并补充文件")
                    continue

                # 合并SKU
                supplement_skus = self.read_skus_from_file(supplement_path)
                if not supplement_skus:
                    self.log(f"补充文件'{supplement_filename}'无有效SKU，跳过")
                    continue

                target_stock_path = os.path.join(license_folder_path, stock_txt_files[0])
                try:
                    stock_skus = self.read_skus_from_file(target_stock_path)
                    new_skus = [sku for sku in supplement_skus if sku not in stock_skus]
                    
                    if new_skus:
                        with open(target_stock_path, "a", encoding="utf-8") as f:
                            f.write("\n".join(new_skus) + "\n")
                        self.log(f"向'{license_match}/{stock_txt_files[0]}'添加 {len(new_skus)} 个新商品")

                    # 归档补充文件
                    processed_path = os.path.join(self.config["processed_folder"], supplement_filename)
                    if os.path.exists(processed_path):
                        name, ext = os.path.splitext(supplement_filename)
                        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
                        processed_path = os.path.join(self.config["processed_folder"], f"{name}_{timestamp}{ext}")
                    shutil.move(supplement_path, processed_path)
                    self.log(f"已归档补充文件: {supplement_filename}")

                except Exception as e:
                    self.log(f"合并补充文件失败: {str(e)}")

        except Exception as e:
            self.log(f"合并文件流程出错: {str(e)}")
        finally:
            self.is_running = False

    async def safe_click(self, xpath, retries=4, delay=3):
        """安全点击元素，增强重试机制和错误处理（使用Playwright实现）"""
        for attempt in range(retries):
            try:
                # 延长等待时间至20秒，增加元素可见性检查
                # 同时等待元素可见且可点击
                element = await self.page.wait_for_selector(xpath, state="visible", timeout=20000)
                
                # 额外检查元素状态
                is_visible = await element.is_visible()
                is_enabled = await element.is_enabled()
                
                if not is_visible or not is_enabled:
                    self.log(f"⚠️ 元素存在但不可交互: {xpath} (可见:{is_visible}, 可用:{is_enabled})")
                    if attempt < retries - 1:
                        current_delay = delay * (attempt + 1)  # 指数退避策略
                        self.log(f"等待{current_delay}秒后重试...")
                        await self.page.wait_for_timeout(current_delay * 1000)
                    continue
                
                # 滚动到元素并等待稳定
                await element.scroll_into_view_if_needed()
                await self.page.wait_for_timeout(1000)  # 增加滚动后等待时间
                
                # 尝试原生点击
                await element.click()
                self.log(f"✅ 原生点击成功（尝试{attempt+1}）: {xpath}")
                return True
            except Exception as e:
                self.log(f"⚠️ 点击尝试 {attempt+1} 失败: {str(e)}")
                
                # 使用JavaScript点击作为备选
                try:
                    element = await self.page.query_selector(xpath)
                    if element:
                        await element.scroll_into_view_if_needed()
                        await self.page.wait_for_timeout(500)
                        await self.page.evaluate("(element) => element.click()", element)
                        await self.page.wait_for_timeout(2000)  # 延长等待时间确保点击生效
                        self.log(f"✅ JavaScript点击成功（尝试{attempt+1}）: {xpath}")
                        return True
                except Exception as js_e:
                    self.log(f"❌ JavaScript点击失败: {str(js_e)}")
            
            if attempt < retries - 1:
                self.log(f"等待{delay}秒后重试...")
                await self.page.wait_for_timeout(delay * 1000)
        self.log(f"❌ 所有{retries}次点击尝试均失败: {xpath}")
        # 最终尝试使用JavaScript强制点击（不等待可点击状态）
        try:
            element = await self.page.query_selector(xpath)
            if element:
                await self.page.evaluate("(element) => element.click()", element)
                self.log(f"✅ 最终JavaScript点击成功: {xpath}")
                return True
        except Exception as e:
            self.log(f"❌ 所有点击尝试失败: {str(e)}")
            return False

    async def switch_to_iframe(self, xpath, retries=3, switch_to_default_first=True):
        """切换iframe（增加重试和状态检查）"""
        for attempt in range(retries):
            try:
                # 先切回默认上下文（避免嵌套iframe问题）
                if switch_to_default_first:
                    await self.page.frame_locator("iframe").first.page()  # 切换到主页面
                    await self.page.wait_for_timeout(1000)
                
                # 等待iframe可见并切换
                iframe_locator = self.page.frame_locator(xpath)
                
                # 检查iframe是否可用（通过等待其中的元素）
                try:
                    await iframe_locator.locator("body").wait_for(timeout=10000)
                    self.log(f"✅ 切换到iframe成功（尝试{attempt+1}）: {xpath}")
                    return iframe_locator
                except Exception as e:
                    self.log(f"⚠️ iframe不可用（尝试{attempt+1}）: {str(e)}")
                    await self.page.wait_for_timeout(1000)
                    continue
            except Exception as e:
                self.log(f"⚠️ 切换iframe失败（尝试{attempt+1}）: {str(e)}")
                # 失败后强制切回默认上下文
                try:
                    await self.page.frame_locator("iframe").first.page()
                except:
                    pass
                await self.page.wait_for_timeout(1000)
        
        self.log(f"❌ 无法切换到iframe: {xpath}")
        return None

    def group_files_by_license(self):
        """按LICENSE组分组（确保顺序正确）"""
        if not os.path.exists(self.config["stock_folder"]):
            self.log(f"库存文件夹不存在: {self.config['stock_folder']}")
            return {}

        # 获取所有库存txt文件（排除已上传记录）
        stock_files = []
        for root, _, files in os.walk(self.config["stock_folder"]):
            for file in files:
                if file.endswith(".txt") and not (file.startswith("~$") or "已上传" in file):
                    stock_files.append(os.path.join(root, file))
        
        if not stock_files:
            self.log("未找到任何库存txt文件（排除已上传记录）")
            return {}

        # 按文件夹名分组（LICENSE组文件夹）
        license_groups = {}
        for file_path in stock_files:
            # 获取文件夹名称作为LICENSE组名
            license_group = os.path.basename(os.path.dirname(file_path))
            if license_group not in license_groups:
                license_groups[license_group] = []
            license_groups[license_group].append(file_path)

        # 自然排序函数（支持数字排序，如杜迪 < 杜迪1 < 杜迪2）
        def natural_sort_key(name):
            parts = re.split(r'(\d+)', name)
            return [int(part) if part.isdigit() else part.lower() for part in parts]

        # 按自然顺序排序所有LICENSE组
        sorted_group_names = sorted(license_groups.keys(), key=natural_sort_key)
        sorted_groups = {group: license_groups[group] for group in sorted_group_names}

        # 日志输出排序结果
        for group in sorted_groups:
            self.log(f"LICENSE组排序: {group}（优先级: 正常，文件数: {len(sorted_groups[group])}）")
        
        return sorted_groups
        
    def read_shop_quota(self):
        """读取店铺限额文件，返回店铺名到剩余数量的映射"""
        shop_quota = {}
        try:
            if not os.path.exists(self.shop_quota_file):
                self.log(f"⚠️ 店铺限额文件不存在: {self.shop_quota_file}")
                return shop_quota
                
            with open(self.shop_quota_file, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or '=' in line or ':' in line:  # 跳过空行和特殊格式行
                        continue
                    
                    try:
                        # 按"--"分割店铺名和数量
                        if '--' in line:
                            shop_name, quota_str = line.split('--', 1)
                            shop_name = shop_name.strip()
                            # 提取数字部分
                            quota_num = int(''.join(filter(str.isdigit, quota_str)))
                            shop_quota[shop_name] = quota_num
                    except Exception as e:
                        self.log(f"⚠️ 解析店铺限额行失败: {line}, 错误: {str(e)}")
                        continue
                        
            self.log(f"✅ 成功读取{len(shop_quota)}个店铺的限额信息")
        except Exception as e:
            self.log(f"❌ 读取店铺限额文件失败: {str(e)}")
            
        return shop_quota
        
    def update_shop_quota(self, shop_name, upload_count):
        """更新指定店铺的剩余可上传数量"""
        try:
            if not os.path.exists(self.shop_quota_file):
                self.log(f"⚠️ 店铺限额文件不存在，无法更新: {self.shop_quota_file}")
                return False
                
            # 读取原文件内容
            with open(self.shop_quota_file, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                
            # 写入更新后的内容
            updated = False
            with open(self.shop_quota_file, 'w', encoding='utf-8') as f:
                for line in lines:
                    original_line = line.strip()
                    if not original_line or '=' in original_line or ':' in original_line:  # 保留空行和特殊格式行
                        f.write(line)
                        continue
                        
                    try:
                        if '--' in original_line:
                            current_shop_name, quota_str = original_line.split('--', 1)
                            current_shop_name = current_shop_name.strip()
                            
                            # 找到目标店铺
                            if current_shop_name == shop_name:
                                # 提取当前数量并减去上传数量
                                current_quota = int(''.join(filter(str.isdigit, quota_str)))
                                new_quota = max(0, current_quota - upload_count)  # 确保不小于0
                                
                                # 构建新的行
                                # 保留原格式的非数字部分
                                non_digit_part = ''.join(filter(lambda x: not x.isdigit(), quota_str))
                                new_line = f"{shop_name}--{non_digit_part}{new_quota}\n"
                                f.write(new_line)
                                updated = True
                                self.log(f"✅ 更新店铺 '{shop_name}' 限额: {current_quota} → {new_quota}")
                            else:
                                f.write(line)
                        else:
                            f.write(line)
                    except Exception as e:
                        self.log(f"⚠️ 更新店铺限额行失败: {original_line}, 错误: {str(e)}")
                        f.write(line)
            
            if updated:
                return True
            else:
                self.log(f"⚠️ 未找到店铺 '{shop_name}' 的限额记录，无法更新")
                return False
                
        except Exception as e:
            self.log(f"❌ 更新店铺限额文件失败: {str(e)}")
            return False

    def get_uploaded_skus(self, license_group):
        """获取已上传的SKU（避免重复上传）"""
        uploaded_file = os.path.join(self.config["uploaded_sku_folder"], f"{license_group}_已上传.txt")
        if not os.path.exists(uploaded_file):
            self.log(f"已上传SKU文件不存在，将创建新文件: {os.path.basename(uploaded_file)}")
            return [], uploaded_file
            
        try:
            with open(uploaded_file, "r", encoding="utf-8", errors="ignore") as f:
                uploaded_skus = [line.strip() for line in f if line.strip()]
            self.log(f"读取到'{license_group}'已上传SKU: {len(uploaded_skus)}个")
            return uploaded_skus, uploaded_file
        except Exception as e:
            self.log(f"读取已上传SKU文件失败: {str(e)}")
            return [], uploaded_file

    def save_uploaded_skus(self, uploaded_file, new_skus):
        """保存已上传的SKU（确保写入成功）"""
        if not new_skus:
            self.log("无新上传的SKU需要保存")
            return True
        
        try:
            with open(uploaded_file, "a", encoding="utf-8") as f:
                f.write("\n".join(new_skus) + "\n")
            self.log(f"成功保存{len(new_skus)}个新上传SKU到: {os.path.basename(uploaded_file)}")
            return True
        except Exception as e:
            self.log(f"保存已上传SKU失败: {str(e)}")
            # 尝试创建父文件夹后重试
            try:
                os.makedirs(os.path.dirname(uploaded_file), exist_ok=True)
                with open(uploaded_file, "a", encoding="utf-8") as f:
                    f.write("\n".join(new_skus) + "\n")
                self.log(f"重试后保存成功: {os.path.basename(uploaded_file)}")
                return True
            except Exception as e2:
                self.log(f"重试保存仍失败: {str(e2)}")
                return False

    def remove_uploaded_skus_from_source(self, stock_path, skus_to_remove):
        """从源文件删除已上传SKU（增加安全检查）"""
        if not skus_to_remove:
            self.log("无SKU需要从源文件删除")
            return True
        
        try:
            # 读取源文件所有SKU
            all_skus = self.read_skus_from_file(stock_path)
            original_count = len(all_skus)
            if not all_skus:
                self.log(f"源文件'{os.path.basename(stock_path)}'为空，无需删除")
                return True
            
            
            # 删除SKU（保留剩余内容）
            remaining_skus = [sku for sku in all_skus if sku not in skus_to_remove]
            with open(stock_path, "w", encoding="utf-8") as f:
                f.write("\n".join(remaining_skus) + "\n")
            
            # 日志记录删除结果
            removed_count = original_count - len(remaining_skus)
            self.log(f"✅ 从源文件删除SKU完成: 原数量{original_count} → 剩余{len(remaining_skus)}（删除{removed_count}个）")
            return True
        except Exception as e:
            self.log(f"❌ 从源文件删除SKU失败: {str(e)}")
            return False

    async def get_table_state(self, frame=None):
        """获取当前表格状态（行数和最后一行关键信息）"""
        target_page = frame if frame else self.page
        try:
            # 尝试所有可能的表格XPath
            target_element_xpaths = [
                "//table[@data-sort and contains(@class, 'table')]/tbody/tr",
                "//table[contains(@class, 'table-hover') and contains(@class, 'table-striped')]/tbody/tr",
                "//div[contains(@class, 'table-container')]//table/tbody/tr",
                "//*[@id='dataTable']/tbody/tr"
            ]
            
            elements = []
            for xpath in target_element_xpaths:
                try:
                    elements = await target_page.locator(xpath).all()
                    if elements:
                        break
                except Exception as e:
                    continue
            
            row_count = len(elements)
            last_row_data = {}
            
            if elements:
                last_element = elements[-1]
                cells = await last_element.locator(".//td").all()
                if len(cells) >= 5:
                    store_id = await cells[1].inner_text()
                    product_number = await cells[2].inner_text()
                    add_time = await cells[4].inner_text()
                    last_row_data = {
                        'store_id': store_id.strip(),
                        'product_number': product_number.strip(),
                        'add_time': add_time.strip()
                    }
            
            return {
                'row_count': row_count,
                'last_row': last_row_data
            }
        except Exception as e:
            self.log(f"获取表格状态失败: {str(e)}")
            return {'row_count': 0, 'last_row': {}}

    async def detect_success_via_script(self, expected_store_id=None, initial_table_state=None):
        """通过表格状态对比+原有条件检测上传成功状态"""
        self.log("开始通过表格状态对比检测上传成功...")
        try:
            # 记录上传提交时间
            submission_time = datetime.now()
            self.log(f"上传提交时间: {submission_time.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]}")
            self.log(f"预期店铺ID: {expected_store_id}")
            self.log(f"初始表格状态: 行数={initial_table_state['row_count']}, 最后行={initial_table_state['last_row'].get('add_time', 'N/A')}")
            
            # 先回到最外层页面，确保上下文正确
            self.log("尝试切换回默认内容...")
            await self.page.bring_to_front()
            await self.page.wait_for_timeout(2000)  # 等待DOM稳定
            
            # 检查iframe层次结构
            self.log("检查iframe层次结构...")
            # 首先检查并切换回内容主iframe
            content_iframe = None
            try:
                content_iframe = await self.switch_to_iframe(self.config["xpaths"]["target_iframe"])
                if content_iframe:
                    self.log(f"找到内容主iframe")
                    await self.page.wait_for_timeout(1000)
            except Exception as e:
                self.log(f"未找到或无法切换到内容主iframe: {str(e)}")
                # 继续尝试在当前上下文中检测
            
            # 延长等待时间并增加轮询次数
            wait_time = 90  # 从60秒延长到90秒
            check_interval = 2  # 每2秒检查一次
            start_time = time.time()
            
            # 记录上一次页面状态，用于检测是否有变化
            last_page_state = None
            consecutive_no_change = 0
            max_consecutive_no_change = 3
            
            # 轮询检测表格变化和翻页
            while time.time() - start_time < wait_time:
                try:
                    # 获取当前表格状态
                    if content_iframe:
                        current_table_state = await self.get_table_state(content_iframe)
                    else:
                        current_table_state = await self.get_table_state()
                    
                    self.log(f"当前表格状态: 行数={current_table_state['row_count']}, 最后行={current_table_state['last_row'].get('add_time', 'N/A')}")
                    
                    # 条件1: 表格行数增加
                    if current_table_state['row_count'] > initial_table_state['row_count']:
                        self.log(f"✅ 表格行数增加: {initial_table_state['row_count']} → {current_table_state['row_count']}")
                        
                        # 检查新行是否符合条件
                        new_row = current_table_state['last_row']
                        if new_row:
                            # 检查添加时间
                            time_match = False
                            if new_row['add_time']:
                                try:
                                    table_time = datetime.strptime(new_row['add_time'], "%Y-%m-%d %H:%M:%S")
                                    time_diff = abs((table_time - submission_time).total_seconds())
                                    if 0 <= time_diff <= 5:
                                        time_match = True
                                        self.log(f"✅ 新行时间匹配: {time_diff}秒")
                                except ValueError:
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
                    
                except Exception as e:
                    self.log(f"检测过程异常: {str(e)}")
                    await self.page.wait_for_timeout(check_interval * 1000)
                
            # 超时处理
            self.log(f"❌ 超时未检测到表格变化（等待{wait_time}秒）")
            return False
        except Exception as e:
            self.log(f"❌ 表格对比检测失败: {str(e)}")
            return False

    async def upload_products(self):
        """核心上传逻辑（使用优化的成功检测方法）"""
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
            self.log("开始执行批量上传任务")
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
            if self.page:
                await self.page.close()
            if self.browser:
                await self.browser.close()
            if self.playwright:
                await self.playwright.stop()
            self.log("✅ 已关闭浏览器和Playwright资源")
        except Exception as e:
            self.log(f"❌ 关闭浏览器时出错: {str(e)}")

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