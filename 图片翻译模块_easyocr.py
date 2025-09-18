import numpy as np
from PIL import Image, ImageDraw, ImageFont
from googletrans import Translator, LANGUAGES
import os
import time
from typing import List, Dict, Tuple, Optional
import logging
import easyocr
import cv2

# 配置日志为DEBUG级别，以便查看详细调试信息
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# 初始化日志
logger.info("图片翻译模块已加载，等待EasyOCR初始化")

class OptimizedImageTranslator:
    def __init__(self, src_lang=None, dest_lang=None, config=None):
        """初始化翻译器"""
        # 配置日志
        logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')
        logging.info("图片翻译模块初始化")
        
        # 保存配置
        self.config = config or {}
        
        # 初始化EasyOCR
        try:
            # 获取OCR配置
            # 支持的语言列表可以根据需要调整
            # 'ch_sim' 表示简体中文, 'en' 表示英文
            languages = ['ch_sim', 'en']
            use_gpu = self.config.get("ocr_use_gpu", False)
            
            # 初始化EasyOCR
            self.ocr = easyocr.Reader(languages, gpu=use_gpu)
            logging.info(f"EasyOCR 初始化成功: 语言={languages}, GPU={use_gpu}")
        except Exception as e:
            logging.error(f"EasyOCR 初始化失败: {e}")
            raise RuntimeError(f"EasyOCR 初始化失败: {e}")
        
        # 初始化谷歌翻译器
        self.translator = Translator()
        
        # 设置支持的语言
        self.supported_langs = LANGUAGES
        
        # 设置字体
        self._setup_fonts()
        
        # 设置源语言和目标语言 - 优先使用传入的参数
        self.src_lang = src_lang or 'zh-cn'
        self.dest_lang = dest_lang or 'ru'
        logging.debug(f"已设置翻译语言: 源语言={self.src_lang}, 目标语言={self.dest_lang}")
        
    def _setup_fonts(self):
        """设置支持多语言的字体"""
        # 尝试加载多种字体，确保不同语言都能正确显示
        self.fonts = {
            'default': ImageFont.load_default(),
            'chinese': None,
            'russian': None,
            'multi': None
        }
        
        # 尝试加载中文字体
        try:
            # 可以替换为你系统中存在的中文字体
            chinese_fonts = ["simhei.ttf", "microsoftyahei.ttf", "simsun.ttc"]
            for font in chinese_fonts:
                try:
                    self.fonts['chinese'] = ImageFont.truetype(font, 20)
                    break
                except:
                    continue
        except Exception as e:
            logger.warning(f"无法加载中文字体: {e}")
            self.fonts['chinese'] = self.fonts['default']
            
        # 尝试加载俄文字体
        try:
            # 可以替换为你系统中存在的俄文字体
            russian_fonts = ["times.ttf", "arial.ttf", "verdana.ttf"]
            for font in russian_fonts:
                try:
                    self.fonts['russian'] = ImageFont.truetype(font, 20)
                    break
                except:
                    continue
        except Exception as e:
            logger.warning(f"无法加载俄文字体: {e}")
            self.fonts['russian'] = self.fonts['default']
            
        # 尝试加载多语言字体
        try:
            self.fonts['multi'] = ImageFont.truetype("arialuni.ttf", 20)
        except:
            self.fonts['multi'] = self.fonts['default']
    
    def preprocess_image(self, img: np.ndarray) -> np.ndarray:
        """预处理图像以提高OCR识别准确率
        
        Args:
            img: 原始图像
            
        Returns:
            预处理后的图像
        """
        # EasyOCR对图像有一定的预处理能力
        # 这里进行基本的预处理，确保图像质量
        
        # 转换为RGB格式
        if len(img.shape) == 3 and img.shape[2] == 3:
            # 如果是BGR格式（OpenCV默认读取为BGR），转换为RGB
            img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        else:
            # 如果是灰度图，转换为RGB
            img_rgb = cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
        
        # 调整图像大小，确保图像尺寸适中
        h, w = img_rgb.shape[:2]
        max_size = 1600  # 设定最大尺寸
        if max(h, w) > max_size:
            scale = max_size / max(h, w)
            new_h, new_w = int(h * scale), int(w * scale)
            img_rgb = cv2.resize(img_rgb, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
        
        # 轻微的高斯模糊去噪
        img_rgb = cv2.GaussianBlur(img_rgb, (1, 1), 0)
        
        return img_rgb
    
    def detect_text(self, image_path: str) -> Tuple[np.ndarray, List[Dict]]:
        """使用EasyOCR检测图片中的文字并返回文字区域和内容
        
        Args:
            image_path: 图片路径
            
        Returns:
            原始图像和文字区域信息列表
        """
        start_time = time.time()
        
        # 读取图片 - 支持中文路径
        try:
            # 使用numpy.fromfile和cv2.imdecode来支持中文路径
            img = cv2.imdecode(np.fromfile(image_path, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError(f"无法读取图片: {image_path}，请检查路径是否正确")
        except UnicodeDecodeError:
            # 如果路径解码失败，尝试另一种方式
            img = cv2.imdecode(np.fromfile(image_path, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError(f"无法读取图片: {image_path}，请检查路径是否正确")
        
        # 复制原始图像用于后续处理
        original_img = img.copy()
        
        try:
            # 使用EasyOCR进行文字识别
            results = self.ocr.readtext(image_path)
            
            text_regions = []
            
            if results:
                for line in results:
                    # EasyOCR的结果格式: [[坐标], 文字, 置信度]
                    coords, text, confidence = line
                    
                    # 提取边界框坐标
                    # coords是[[x1,y1], [x2,y2], [x3,y3], [x4,y4]]的格式
                    # 转换为x, y, w, h的格式
                    x_coords = [point[0] for point in coords]
                    y_coords = [point[1] for point in coords]
                    x = int(min(x_coords))
                    y = int(min(y_coords))
                    w = int(max(x_coords) - x)
                    h = int(max(y_coords) - y)
                    
                    # 稍微扩大边界框，确保包含完整文字
                    padding = int(min(w, h) * 0.1)
                    x = max(0, x - padding)
                    y = max(0, y - padding)
                    w += 2 * padding
                    h += 2 * padding
                    
                    text_regions.append({
                        'box': (x, y, w, h),
                        'text': text,
                        'confidence': float(confidence) * 100  # 将置信度转换为百分比
                    })
            
            # 按置信度排序，过滤低置信度结果
            text_regions = [r for r in text_regions if r['confidence'] > 60]
            text_regions.sort(key=lambda x: x['confidence'], reverse=True)
            
            logger.info(f"EasyOCR文字检测完成，找到 {len(text_regions)} 个文字区域，耗时 {time.time() - start_time:.2f} 秒")
            return original_img, text_regions
            
        except Exception as e:
            logger.error(f"EasyOCR文字检测失败: {str(e)}")
            return original_img, []
    
    def translate_text(self, text: str) -> str:
        """将文字翻译为指定语言，增加错误处理和重试机制
        
        Args:
            text: 要翻译的文字
            
        Returns:
            翻译后的文字
        """
        if not text.strip():
            return ""
            
        max_attempts = 3
        for attempt in range(max_attempts):
            try:
                translation = self.translator.translate(text, src=self.src_lang, dest=self.dest_lang)
                return translation.text
            except Exception as e:
                logger.warning(f"翻译尝试 {attempt + 1} 失败: {e}")
                if attempt < max_attempts - 1:
                    time.sleep(1)  # 重试前等待1秒
        
        logger.error(f"多次尝试后翻译仍失败，返回原文: {text[:50]}...")
        return text  # 多次尝试失败后返回原文
    
    def get_background_color(self, img: np.ndarray, x: int, y: int, w: int, h: int) -> Tuple[int, int, int]:
        """智能检测文字区域周围的背景颜色
        
        Args:
            img: 原始图像
            x, y, w, h: 文字区域的坐标和尺寸
            
        Returns:
            背景颜色的RGB值
        """
        # 从文字区域周围取点来确定背景色
        height, width = img.shape[:2]
        sample_points = []
        
        # 上方采样
        if y > 5:
            for i in range(max(1, w // 5)):
                px = min(x + i * (w // max(1, w // 5)), width - 1)
                py = y - 3
                sample_points.append(img[py, px])
        
        # 下方采样
        if y + h + 5 < height:
            for i in range(max(1, w // 5)):
                px = min(x + i * (w // max(1, w // 5)), width - 1)
                py = y + h + 3
                sample_points.append(img[py, px])
        
        # 左侧采样
        if x > 5:
            for i in range(max(1, h // 5)):
                px = x - 3
                py = min(y + i * (h // max(1, h // 5)), height - 1)
                sample_points.append(img[py, px])
        
        # 右侧采样
        if x + w + 5 < width:
            for i in range(max(1, h // 5)):
                px = x + w + 3
                py = min(y + i * (h // max(1, h // 5)), height - 1)
                sample_points.append(img[py, px])
        
        # 如果没有采样点，使用白色作为默认
        if not sample_points:
            return (255, 255, 255)
            
        # 取最常见的颜色作为背景色
        color_counts = {}
        for color in sample_points:
            rgb = tuple(color)
            color_counts[rgb] = color_counts.get(rgb, 0) + 1
        
        return max(color_counts.items(), key=lambda x: x[1])[0]
    
    def replace_text_in_image(self, img: np.ndarray, text_regions: List[Dict], output_path: str) -> np.ndarray:
        """在图片中替换文字，优化了字体大小和背景处理
        
        Args:
            img: 原始图像
            text_regions: 文字区域信息列表
            output_path: 输出图片路径
            
        Returns:
            处理后的图像
        """
        start_time = time.time()
        
        # 转换为PIL Image以便处理文字
        pil_img = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil_img)
        
        # 为每个文字区域替换内容
        for i, region in enumerate(text_regions, 1):
            x, y, w, h = region['box']
            original_text = region['text']
            
            # 显示处理进度
            if i % 5 == 0 or i == len(text_regions):
                logger.info(f"处理进度: {i}/{len(text_regions)} 个文字区域")
            
            # 翻译文字
            translated_text = self.translate_text(original_text)
            
            # 检测背景色，用于覆盖原文字
            bgr_color = self.get_background_color(img, x, y, w, h)
            rgb_color = (bgr_color[2], bgr_color[1], bgr_color[0])  # 转换BGR为RGB
            
            # 用背景色覆盖原文字
            draw.rectangle([x, y, x+w, y+h], fill=rgb_color)
            
            # 智能计算字体大小，考虑文字长度和区域大小
            # 先估计字符平均宽度
            test_text = "abcdefghijklmnopqrstuvwxyz"
            font = self.fonts['russian']
            
            # 计算适合的字体大小
            base_font_size = min(h, w) // 2
            max_font_size = min(h * 0.9, w)
            min_font_size = max(8, int(max_font_size * 0.3))
            
            # 根据文字长度调整字体大小
            estimated_length = len(translated_text)
            if estimated_length > 0:
                char_width = w / estimated_length
                font_size = min(int(char_width * 1.5), max_font_size)
                font_size = max(font_size, min_font_size)
            else:
                font_size = base_font_size
            
            # 设置字体
            try:
                font = ImageFont.truetype("arialuni.ttf", font_size)
            except:
                try:
                    font = self.fonts['russian'].font_variant(size=font_size)
                except:
                    font = self.fonts['default']
            
            # 计算文字位置，使其居中
            text_bbox = draw.textbbox((0, 0), translated_text, font=font)
            text_width = text_bbox[2] - text_bbox[0]
            text_height = text_bbox[3] - text_bbox[1]
            
            # 水平居中
            text_x = x + (w - text_width) // 2
            # 垂直居中
            text_y = y + (h - text_height) // 2
            
            # 确保文字在区域内
            text_x = max(x, min(text_x, x + w - text_width))
            text_y = max(y, min(text_y, y + h - text_height))
            
            # 绘制翻译后的文字
            draw.text((text_x, text_y), translated_text, font=font, fill=(0, 0, 0))
            
            logger.debug(f"替换: {original_text} -> {translated_text}")
        
        # 保存结果
        result_img = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
        cv2.imwrite(output_path, result_img)
        logger.info(f"翻译后的图片已保存至: {output_path}，耗时 {time.time() - start_time:.2f} 秒")
        
        return result_img
    
    def process_image(self, input_path: str, output_path: Optional[str] = None, 
                     show_preview: bool = False) -> Optional[np.ndarray]:
        """处理图片的完整流程，增加了预览功能
        
        Args:
            input_path: 输入图片路径
            output_path: 输出图片路径，None则自动生成
            show_preview: 是否显示处理前后的预览
            
        Returns:
            处理后的图像，出错时返回None
        """
        start_time = time.time()
        
        # 验证输入文件
        if not os.path.exists(input_path):
            logger.error(f"输入文件不存在: {input_path}")
            return None
            
        # 确定输出路径
        if not output_path:
            dir_name, file_name = os.path.split(input_path)
            name, ext = os.path.splitext(file_name)
            output_path = os.path.join(dir_name, f"{name}_translated{ext}")
        
        try:
            # 检测文字
            img, text_regions = self.detect_text(input_path)
            
            if not text_regions:
                logger.warning("未检测到任何文字")
                return None
            
            # 替换文字并保存
            result_img = self.replace_text_in_image(img, text_regions, output_path)
            
            # 显示预览
            if show_preview and result_img is not None:
                # 调整图片大小以便预览
                preview_size = (800, 600)
                original_preview = cv2.resize(img, preview_size, interpolation=cv2.INTER_AREA)
                result_preview = cv2.resize(result_img, preview_size, interpolation=cv2.INTER_AREA)
                
                # 拼接显示
                combined = np.hstack((original_preview, result_preview))
                cv2.imshow("Original (Left) vs Translated (Right)", combined)
                cv2.waitKey(0)
                cv2.destroyAllWindows()
            
            logger.info(f"处理完成！总耗时 {time.time() - start_time:.2f} 秒")
            return result_img
            
        except Exception as e:
            logger.error(f"处理过程中出错: {str(e)}", exc_info=True)
            return None

if __name__ == "__main__":
    # 使用示例
    try:
        # 创建翻译器实例，中文转俄文
        translator = OptimizedImageTranslator(src_lang='zh-cn', dest_lang='ru')
        
        # 输入图片路径（请替换为你的图片路径）
        # 如果没有测试图片，可以创建一个简单的
        # 创建一个测试图片
        img = np.ones((300, 600, 3), dtype=np.uint8) * 255  # 白色背景
        cv2.putText(img, 'Hello World', (50, 100), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 3)
        cv2.putText(img, '你好，世界', (50, 200), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 255), 3)
        cv2.imwrite('test_image.jpg', img)
        
        input_image = "test_image.jpg"
        # 输出图片路径
        output_image = "output_image.jpg"
        
        # 处理图片，设置show_preview=True可以显示处理前后对比
        result = translator.process_image(input_image, output_image, show_preview=False)
        
        if result is not None:
            print(f"翻译完成！结果已保存至: {output_image}")
    except Exception as e:
        logger.error(f"程序运行出错: {e}")