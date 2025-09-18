import asyncio
import os

# 从playwright_browser_manager导入改进的浏览器池管理功能
from playwright_browser_manager import (
    get_browser_pool_manager,
    get_shared_browser,
    release_shared_browser,
    get_shared_page
)

# 模拟两个不同的模块
async def module_a():
    """模块A的模拟实现，使用浏览器资源"""
    print("模块A: 开始使用浏览器资源")
    browser_id = "shared_browser"
    module_id = "module_a"
    page_id = "page_a"
    
    try:
        # 获取浏览器实例
        browser_result = await get_shared_browser(browser_id, module_id)
        if not browser_result:
            # 如果没有可用实例，创建一个新实例
            manager = await get_browser_pool_manager()
            browser_result = await manager.create_browser(browser_id)
            if not browser_result:
                print("模块A: 获取浏览器实例失败")
                return
            # 标记该实例被当前模块使用
            await manager.release_browser(browser_id, module_id)
            await manager.get_browser(browser_id, module_id)
        
        browser, context = browser_result
        print(f"模块A: 成功获取浏览器实例，browser={browser}")
        
        # 获取页面实例
        page = await get_shared_page(browser_id, page_id, module_id)
        if not page:
            page = await context.new_page()
        print(f"模块A: 成功获取页面实例，page={page}")
        
        # 访问一个测试页面
        await page.goto("https://www.example.com")
        title = await page.title()
        print(f"模块A: 页面标题: {title}")
        
        # 模拟模块A的工作
        print("模块A: 正在执行操作...")
        await asyncio.sleep(2)
        
        # 模拟模块B在模块A使用浏览器时尝试访问
        print("模块A: 通知模块B可以开始使用浏览器")
        await module_b()
        
        # 继续模块A的工作
        await asyncio.sleep(1)
        print("模块A: 操作完成")
        
    finally:
        # 释放页面资源
        try:
            if 'page' in locals() and page:
                # 直接关闭页面，因为没有release_shared_page函数
                await page.close()
                print("模块A: 页面已关闭")
        except Exception as e:
            print(f"模块A: 关闭页面时出错: {e}")
        
        # 释放浏览器资源
        try:
            await release_shared_browser(browser_id, module_id)
            print("模块A: 浏览器资源已释放到池中")
        except Exception as e:
            print(f"模块A: 释放浏览器时出错: {e}")

async def module_b():
    """模块B的模拟实现，尝试共享模块A的浏览器资源"""
    print("\n模块B: 开始尝试共享浏览器资源")
    browser_id = "shared_browser"
    module_id = "module_b"
    page_id = "page_b"
    
    try:
        # 尝试获取与模块A相同的浏览器实例
        browser_result = await get_shared_browser(browser_id, module_id)
        if not browser_result:
            print("模块B: 获取共享浏览器实例失败")
            return
        
        browser, context = browser_result
        print(f"模块B: 成功获取共享浏览器实例，browser={browser}")
        
        # 获取页面实例
        page = await get_shared_page(browser_id, page_id, module_id)
        if not page:
            page = await context.new_page()
        print(f"模块B: 成功获取页面实例，page={page}")
        
        # 访问另一个测试页面
        await page.goto("https://www.example.org")
        title = await page.title()
        print(f"模块B: 页面标题: {title}")
        
        # 模拟模块B的工作
        print("模块B: 正在执行操作...")
        await asyncio.sleep(2)
        print("模块B: 操作完成")
        
    finally:
        # 释放页面资源
        try:
            if 'page' in locals() and page:
                # 直接关闭页面，因为没有release_shared_page函数
                await page.close()
                print("模块B: 页面已关闭")
        except Exception as e:
            print(f"模块B: 关闭页面时出错: {e}")
        
        # 释放浏览器资源
        try:
            await release_shared_browser(browser_id, module_id)
            print("模块B: 浏览器资源已释放到池中")
        except Exception as e:
            print(f"模块B: 释放浏览器时出错: {e}")

async def main():
    """主测试函数"""
    print("开始测试浏览器池管理器的模块间资源共享功能...")
    
    # 获取浏览器池管理器并打印初始状态
    manager = await get_browser_pool_manager()
    print(f"初始浏览器实例数量: {manager.get_instance_count()}")
    
    # 启动模块A，它会在适当的时候启动模块B
    await module_a()
    
    # 等待一小段时间，让所有资源释放完成
    await asyncio.sleep(1)
    
    # 打印最终状态
    print(f"\n最终浏览器实例数量: {manager.get_instance_count()}")
    
    # 关闭所有浏览器实例
    print("\n关闭所有浏览器实例...")
    await manager.close_all()
    print("测试完成!")

if __name__ == "__main__":
    # 运行主测试函数
    asyncio.run(main())