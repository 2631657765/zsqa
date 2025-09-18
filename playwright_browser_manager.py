import asyncio
import os
import time
import asyncio
from playwright.async_api import async_playwright, Playwright, Browser, Page, BrowserContext
import logging
from typing import Optional, Dict, Any, Tuple, Set

# 配置日志
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class BrowserInstanceInfo:
    """存储浏览器实例的详细信息"""
    def __init__(self, browser: Browser, context: BrowserContext, user_data_dir: Optional[str] = None):
        self.browser = browser
        self.context = context
        self.user_data_dir = user_data_dir
        self.available = True
        self.last_used = time.time()
        self.usage_count = 0
        self.modules_using = set()  # 使用该实例的模块集合

class BrowserPoolManager:
    """改进版浏览器实例池管理器，用于在模块间安全共享浏览器实例"""
    _instance = None
    _lock = asyncio.Lock()
    
    @classmethod
    async def get_instance(cls):
        """获取单例实例（异步版本）"""
        async with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
                await cls._instance._init_manager()
            return cls._instance
    
    def __init__(self):
        """初始化浏览器池管理器"""
        self.playwright: Optional[Playwright] = None
        self.browser_pool: Dict[str, BrowserInstanceInfo] = {}
        self.pages: Dict[str, Page] = {}
        self.max_instances = 3  # 最大浏览器实例数
        self.is_initialized = False
        self.config: Dict[str, Any] = {
            "headless": False,
            "args": [
                "--start-maximized",
                "--disable-extensions",
                "--disable-features=IsolateOrigins,site-per-process",
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",  # 增加稳定性
                "--disable-gpu",  # 禁用GPU加速
                "--disable-dev-shm-usage"  # 禁用/dev/shm使用，防止内存问题
            ],
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"
        }
        self._browser_lock = asyncio.Lock()
        self._page_lock = asyncio.Lock()
        self._cleanup_timer = None
    
    async def _init_manager(self):
        """异步初始化管理器"""
        if not self.is_initialized:
            try:
                self.playwright = await async_playwright().start()
                self.is_initialized = True
                logger.info("Playwright已成功启动")
                
                # 启动定期清理任务
                self._start_cleanup_task()
            except Exception as e:
                logger.error(f"初始化Playwright失败: {str(e)}")
                self.is_initialized = False
    
    def _start_cleanup_task(self):
        """启动定期清理不活跃实例的任务"""
        async def cleanup_task():
            while True:
                await asyncio.sleep(300)  # 每5分钟执行一次清理
                await self._cleanup_inactive_instances()
        
        # 在后台运行清理任务
        if self._cleanup_timer is None:
            self._cleanup_timer = asyncio.create_task(cleanup_task())
    
    async def _cleanup_inactive_instances(self):
        """清理不活跃的浏览器实例"""
        async with self._browser_lock:
            current_time = time.time()
            # 找出所有可用且超过30分钟未使用的实例
            inactive_instances = [
                (k, v) for k, v in self.browser_pool.items()
                if v.available and (current_time - v.last_used > 1800)
            ]
            
            # 按最后使用时间排序，优先清理最久未使用的
            inactive_instances.sort(key=lambda x: x[1].last_used)
            
            # 最多清理一半的不活跃实例
            instances_to_clean = len(inactive_instances) // 2
            for i in range(min(instances_to_clean, len(inactive_instances))):
                browser_id = inactive_instances[i][0]
                await self._close_browser(browser_id)
    
    async def create_browser(self, browser_id: str = "default", user_data_dir: Optional[str] = None, **kwargs) -> Optional[Tuple[Browser, BrowserContext]]:
        """创建一个新的浏览器实例"""
        if not self.is_initialized or not self.playwright:
            await self._init_manager()
            if not self.is_initialized:
                return None
        
        async with self._browser_lock:
            # 检查实例数量是否已达上限
            if len(self.browser_pool) >= self.max_instances:
                # 尝试清理不活跃实例以腾出空间
                await self._cleanup_inactive_instances()
                
                # 如果仍然达到上限，返回None
                if len(self.browser_pool) >= self.max_instances:
                    logger.warning(f"浏览器实例已达上限({self.max_instances})，无法创建新实例")
                    return None
        
        try:
            # 合并配置
            browser_config = self.config.copy()
            browser_config.update(kwargs)
            
            logger.info(f"正在创建浏览器实例: {browser_id}")
            
            if user_data_dir:
                # 使用用户数据目录启动浏览器
                context = await self.playwright.chromium.launch_persistent_context(
                    user_data_dir=user_data_dir,
                    headless=browser_config["headless"],
                    args=browser_config["args"],
                    user_agent=browser_config["user_agent"],
                    ignore_https_errors=True
                )
                browser = context.browser()
            else:
                # 传统方式启动浏览器
                browser = await self.playwright.chromium.launch(
                    headless=browser_config["headless"],
                    args=browser_config["args"]
                )
                context = await browser.new_context(
                    user_agent=browser_config["user_agent"]
                )
            
            # 创建浏览器实例信息
            browser_info = BrowserInstanceInfo(browser, context, user_data_dir)
            
            # 将实例添加到池中
            async with self._browser_lock:
                self.browser_pool[browser_id] = browser_info
            
            logger.info(f"浏览器实例 {browser_id} 创建成功")
            return browser, context
        except Exception as e:
            logger.error(f"创建浏览器实例 {browser_id} 失败: {str(e)}")
            return None
    
    async def get_browser(self, browser_id: str = "default", module_id: str = "default") -> Optional[Tuple[Browser, BrowserContext]]:
        """获取指定的浏览器实例，如果不存在则创建"""
        async with self._browser_lock:
            # 检查是否已有可用实例
            if browser_id in self.browser_pool:
                browser_info = self.browser_pool[browser_id]
                if browser_info.available:
                    browser_info.available = False
                    browser_info.last_used = time.time()
                    browser_info.usage_count += 1
                    browser_info.modules_using.add(module_id)
                    logger.info(f"模块 {module_id} 获取了浏览器实例 {browser_id}")
                    return browser_info.browser, browser_info.context
        
        # 如果没有可用实例，尝试创建新实例
        result = await self.create_browser(browser_id)
        if result:
            browser, context = result
            # 标记为被当前模块使用
            async with self._browser_lock:
                if browser_id in self.browser_pool:
                    self.browser_pool[browser_id].available = False
                    self.browser_pool[browser_id].modules_using.add(module_id)
            return browser, context
        
        return None
    
    async def release_browser(self, browser_id: str, module_id: str = "default"):
        """释放浏览器实例回池中"""
        async with self._browser_lock:
            if browser_id in self.browser_pool:
                browser_info = self.browser_pool[browser_id]
                # 移除使用该实例的模块标记
                if module_id in browser_info.modules_using:
                    browser_info.modules_using.remove(module_id)
                
                # 如果没有模块在使用该实例，则标记为可用
                if not browser_info.modules_using:
                    browser_info.available = True
                    browser_info.last_used = time.time()
                    logger.info(f"浏览器实例 {browser_id} 已被模块 {module_id} 释放")
                else:
                    logger.info(f"浏览器实例 {browser_id} 仍被其他模块使用: {browser_info.modules_using}")
    
    async def _close_browser(self, browser_id: str):
        """关闭指定的浏览器实例"""
        browser_info = None
        
        # 先获取并移除浏览器实例信息
        async with self._browser_lock:
            if browser_id in self.browser_pool:
                browser_info = self.browser_pool[browser_id]
                del self.browser_pool[browser_id]
            else:
                logger.warning(f"尝试关闭不存在的浏览器实例: {browser_id}")
                return
        
        # 关闭浏览器实例（在锁外执行以避免阻塞）
        if browser_info:
            try:
                # 先关闭该浏览器下的所有页面
                page_ids_to_remove = []
                async with self._page_lock:
                    for full_page_id in list(self.pages.keys()):
                        if full_page_id.startswith(f"{browser_id}_"):
                            page_ids_to_remove.append(full_page_id)
                
                for full_page_id in page_ids_to_remove:
                    try:
                        if full_page_id in self.pages:
                            await self.pages[full_page_id].close()
                            del self.pages[full_page_id]
                    except Exception as e:
                        logger.error(f"关闭页面实例失败: {str(e)}")
                
                # 关闭上下文和浏览器
                if browser_info.context:
                    await browser_info.context.close()
                if browser_info.browser:
                    await browser_info.browser.close()
                
                logger.info(f"浏览器实例 {browser_id} 已成功关闭")
            except Exception as e:
                logger.error(f"关闭浏览器实例 {browser_id} 时出错: {str(e)}")
    
    async def create_page(self, browser_id: str = "default", page_id: str = "default") -> Optional[Page]:
        """创建一个新的页面实例"""
        # 确保浏览器实例存在
        browser_info = None
        async with self._browser_lock:
            if browser_id in self.browser_pool:
                browser_info = self.browser_pool[browser_id]
        
        if not browser_info or not browser_info.browser:
            # 尝试获取或创建浏览器实例
            browser_result = await self.get_browser(browser_id)
            if not browser_result:
                return None
            browser, context = browser_result
        else:
            browser = browser_info.browser
            context = browser_info.context
        
        try:
            # 检查页面是否已存在
            full_page_id = f"{browser_id}_{page_id}"
            async with self._page_lock:
                if full_page_id in self.pages:
                    return self.pages[full_page_id]
            
            logger.info(f"正在创建页面实例: {page_id} (浏览器: {browser_id})")
            page = await context.new_page()
            
            # 设置用户代理
            await page.set_extra_http_headers({"User-Agent": self.config["user_agent"]})
            
            # 禁用自动化控制检测
            await page.context.add_init_script("""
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
            
            # 将页面添加到跟踪列表
            async with self._page_lock:
                self.pages[full_page_id] = page
            
            logger.info(f"页面实例 {page_id} 创建成功")
            return page
        except Exception as e:
            logger.error(f"创建页面实例 {page_id} 失败: {str(e)}")
            return None
    
    async def close_page(self, browser_id: str = "default", page_id: str = "default"):
        """关闭指定的页面实例"""
        full_page_id = f"{browser_id}_{page_id}"
        page_to_close = None
        
        # 先获取并移除页面实例引用（在锁内执行）
        async with self._page_lock:
            if full_page_id in self.pages:
                page_to_close = self.pages[full_page_id]
                del self.pages[full_page_id]
            else:
                logger.warning(f"尝试关闭不存在的页面实例: {page_id} (浏览器: {browser_id})")
                return
        
        # 在锁外关闭页面以避免阻塞
        if page_to_close:
            try:
                await page_to_close.close()
                logger.info(f"页面实例 {page_id} (浏览器: {browser_id}) 已关闭")
            except Exception as e:
                logger.error(f"关闭页面实例 {page_id} 失败: {str(e)}")
    
    async def get_page(self, browser_id: str = "default", page_id: str = "default", module_id: str = "default") -> Optional[Page]:
        """获取指定的页面实例，如果不存在则创建"""
        # 首先尝试获取现有的页面
        full_page_id = f"{browser_id}_{page_id}"
        async with self._page_lock:
            if full_page_id in self.pages:
                logger.info(f"返回现有页面实例: {page_id} (浏览器: {browser_id})")
                return self.pages[full_page_id]
        
        # 如果页面不存在，确保浏览器实例可用并创建新页面
        browser_result = await self.get_browser(browser_id, module_id)
        if not browser_result:
            return None
        
        # 创建新页面
        return await self.create_page(browser_id, page_id)
    
    async def close_all(self):
        """关闭所有浏览器实例和页面"""
        # 取消清理任务
        if self._cleanup_timer:
            self._cleanup_timer.cancel()
            try:
                await self._cleanup_timer
            except asyncio.CancelledError:
                pass
            self._cleanup_timer = None
        
        # 先关闭所有页面
        page_ids = []
        async with self._page_lock:
            page_ids = list(self.pages.keys())
        
        for full_page_id in page_ids:
            parts = full_page_id.split("_", 1)
            browser_id = parts[0]
            page_id = parts[1] if len(parts) > 1 else "default"
            await self.close_page(browser_id, page_id)
        
        # 再关闭所有浏览器
        browser_ids = []
        async with self._browser_lock:
            browser_ids = list(self.browser_pool.keys())
        
        for browser_id in browser_ids:
            await self._close_browser(browser_id)
        
        # 关闭Playwright
        if self.playwright:
            self.playwright.stop()
            self.playwright = None
            self.is_initialized = False
            logger.info("Playwright 已停止")
    
    def update_config(self, new_config: dict):
        """更新配置"""
        self.config.update(new_config)
        logger.info(f"配置已更新: {new_config}")
    
    def get_instance_count(self):
        """获取当前浏览器实例数量"""
        return len(self.browser_pool)

# 创建全局的BrowserPoolManager实例
_browser_pool_manager = None
_browser_pool_manager_lock = asyncio.Lock()

async def get_browser_pool_manager() -> BrowserPoolManager:
    """获取全局的BrowserPoolManager实例"""
    global _browser_pool_manager, _browser_pool_manager_lock
    async with _browser_pool_manager_lock:
        if _browser_pool_manager is None:
            _browser_pool_manager = BrowserPoolManager()
            await _browser_pool_manager._init_manager()
        return _browser_pool_manager

async def get_shared_browser(browser_id: str = "default", module_id: str = "default") -> Optional[Tuple[Browser, BrowserContext]]:
    """获取可共享的浏览器实例"""
    manager = await get_browser_pool_manager()
    return await manager.get_browser(browser_id, module_id)

async def release_shared_browser(browser_id: str, module_id: str = "default"):
    """释放共享的浏览器实例回池中"""
    manager = await get_browser_pool_manager()
    await manager.release_browser(browser_id, module_id)

async def get_shared_page(browser_id: str = "default", page_id: str = "default", module_id: str = "default") -> Optional[Page]:
    """获取可共享的页面实例"""
    manager = await get_browser_pool_manager()
    return await manager.get_page(browser_id, page_id, module_id)

async def close_all_browsers():
    """关闭所有浏览器"""
    manager = await get_browser_pool_manager()
    await manager.close_all()

if __name__ == "__main__":
    """测试BrowserPoolManager功能"""
    async def test_browser_pool_manager():
        try:
            # 获取管理器实例
            manager = await get_browser_pool_manager()
            
            # 模拟模块1获取浏览器实例
            browser1, context1 = await manager.get_browser("shared_browser", "module1")
            if not browser1:
                print("模块1获取浏览器实例失败")
                return
            
            # 模拟模块2尝试获取同一个浏览器实例
            browser2, context2 = await manager.get_browser("shared_browser", "module2")
            if not browser2:
                print("模块2获取浏览器实例失败")
                return
            
            # 验证是否是同一个浏览器实例
            print(f"模块1和模块2是否共享同一个浏览器实例: {browser1 == browser2}")
            
            # 模块1创建并使用页面
            page1 = await manager.create_page("shared_browser", "page1")
            if not page1:
                print("创建页面1失败")
                return
            await page1.goto("https://www.baidu.com")
            print(f"页面1标题: {await page1.title()}")
            
            # 模块2创建并使用页面
            page2 = await manager.create_page("shared_browser", "page2")
            if not page2:
                print("创建页面2失败")
                return
            await page2.goto("https://www.bing.com")
            print(f"页面2标题: {await page2.title()}")
            
            # 模块1释放浏览器
            await manager.release_browser("shared_browser", "module1")
            
            # 验证浏览器仍然被模块2使用
            browser_info = manager.browser_pool["shared_browser"]
            print(f"浏览器实例被以下模块使用: {browser_info.modules_using}")
            
            # 模块2释放浏览器
            await manager.release_browser("shared_browser", "module2")
            
            # 验证浏览器已标记为可用
            browser_info = manager.browser_pool["shared_browser"]
            print(f"浏览器实例是否可用: {browser_info.available}")
            
            # 关闭所有资源
            await manager.close_all()
            
        except Exception as e:
            print(f"测试失败: {str(e)}")
    
    # 运行测试
    asyncio.run(test_browser_pool_manager())