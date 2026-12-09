import sys
import torch

import os
os.environ['KMP_DUPLICATE_LIB_OK']='True'

# # Python 版本
# print(f"Python版本: {sys.version}")

# # CUDA 版本
# print(f"CUDA是否可用: {torch.cuda.is_available()}")
# if torch.cuda.is_available():
#     print(f"CUDA版本: {torch.version.cuda}")
#     print(f"当前CUDA设备: {torch.cuda.get_device_name(0)}")

# # PyTorch 版本
# print(f"PyTorch版本: {torch.__version__}")

if os.environ.get("LW_CUDA_DEBUG_BLOCKING", "0") == "1":
    os.environ["CUDA_LAUNCH_BLOCKING"] = "1"

# selection_helper.py
import gradio as gr
from typing import Iterable

# 创建一个类来管理共享变量
class SelectionState:
    def __init__(self):
        self.selected_row = None

    def get_selected_row(self):
        return self.selected_row

    def set_selected_row(self, row):
        self.selected_row = row

# 创建全局实例
state = SelectionState()

def selection_fn(evt: gr.SelectData):
    """
    获取驱动任务列表中选中的行索引。

    参数:
        evt (gr.SelectData): 选择事件数据
    """
    # print(evt)
    if evt is not None:
        state.set_selected_row(evt.index[0])
        # print("selected_row ", state.get_selected_row())
    else:
        state.set_selected_row(None)



# 创建一个类来管理共享变量
class SelectionImageState:
    def __init__(self):
        self.selected_image = None

    def get_selected_image(self):
        return self.selected_image

    def set_selected_image(self, row):
        self.selected_image = row

# 创建全局实例
select_image_state = SelectionImageState()


# 创建一个类来管理账号选择状态
class AccountSelectionState:
    def __init__(self):
        self.selected_account_id = None

    def get_selected_account_id(self):
        return self.selected_account_id

    def set_selected_account_id(self, account_id):
        self.selected_account_id = account_id

# 创建全局实例
account_state = AccountSelectionState()


# 创建一个类来管理批量任务选择状态
class BatchTaskSelectionState:
    def __init__(self):
        self.selected_task_row = None
        self.selected_task_data = None

    def get_selected_task_row(self):
        return self.selected_task_row

    def set_selected_task_row(self, row):
        self.selected_task_row = row

    def get_selected_task_data(self):
        return self.selected_task_data

    def set_selected_task_data(self, data):
        self.selected_task_data = data

# 创建全局实例
batch_task_state = BatchTaskSelectionState()


# 创建一个类来管理素材选择状态
class MaterialSelectionState:
    def __init__(self):
        self.selected_row = None
        self.selected_value = None

    def get_selected_row(self):
        return self.selected_row

    def set_selected_row(self, row):
        self.selected_row = row

    def get_selected_value(self):
        return self.selected_value

    def set_selected_value(self, value):
        self.selected_value = value

# 创建全局实例
material_state = MaterialSelectionState()


def material_selection_fn(evt: gr.SelectData):
    """
    获取素材列表中选中的行索引和值。

    参数:
        evt (gr.SelectData): 选择事件数据
    """
    if evt is not None:
        idx = getattr(evt, "index", None)
        if isinstance(idx, (list, tuple)):
            row_idx = idx[0] if idx else None
        else:
            row_idx = idx
        material_state.set_selected_row(row_idx)
        material_state.set_selected_value(getattr(evt, "value", None))
    else:
        material_state.set_selected_row(None)
        material_state.set_selected_value(None)


def batch_task_selection_fn(evt: gr.SelectData):
    """
    获取批量任务列表中选中的任务数据。

    参数:
        evt (gr.SelectData): 选择事件数据
    """
    if evt is not None and evt.index is not None:
        # evt.index[0] 是行索引
        row_index = evt.index[0]
        # evt.value 包含选中单元格的值
        batch_task_state.set_selected_task_row(row_index)
        
        # 导入任务管理器获取完整任务数据
        try:
            from app_kb import _BATCH_TASK_MANAGER
            tasks = _BATCH_TASK_MANAGER.get_all_tasks()
            if 0 <= row_index < len(tasks):
                task_data = tasks[row_index]
                batch_task_state.set_selected_task_data(task_data)
                print(f"[批量任务选择] 已选择任务: {task_data.get('task_name', '未知')}")
        except Exception as e:
            print(f"[批量任务选择] 获取任务数据失败: {e}")
            batch_task_state.set_selected_task_data(None)
    else:
        batch_task_state.set_selected_task_row(None)
        batch_task_state.set_selected_task_data(None)


def get_selected_value():
    """获取选中的任务数据（用于删除等操作）"""
    task_data = batch_task_state.get_selected_task_data()
    if task_data:
        # 返回任务ID等关键信息
        return [
            task_data.get('task_id'),
            task_data.get('task_name'),
            task_data.get('status')
        ]
    return None


def account_selection_fn(evt: gr.SelectData):
    """
    获取账号列表中选中的账号ID。

    参数:
        evt (gr.SelectData): 选择事件数据
    """
    if evt is not None and evt.index is not None:
        # evt.index[0] 是行索引
        row_index = evt.index[0]
        # 导入需要在函数内部进行，避免循环依赖
        from social_upload.account_manager import get_all_accounts
        accounts = get_all_accounts()
        if 0 <= row_index < len(accounts):
            # accounts[row_index][3] 是 ID 列
            account_id = accounts[row_index][3]
            account_state.set_selected_account_id(account_id)
            print(f"[账号选择] 已选择账号 ID: {account_id}")
    else:
        account_state.set_selected_account_id(None)


def select_image(evt: gr.SelectData, gallery):
    update_image_paths_and_labels = lambda: []

    """
    选择图像并更新选中的图像。

    参数:
        evt (gr.SelectData): 选择事件数据
        gallery (gr.Gallery): 图像库

    返回:
        str: 选中图像的名称
    """
    image_paths_and_labels = update_image_paths_and_labels()

    selected_index = evt.index

    #print("selected_index ", selected_index)
    #print("len(image_paths_and_labels) ", len(image_paths_and_labels))

    if image_paths_and_labels and 0 <= selected_index < len(image_paths_and_labels):
        selected_image = image_paths_and_labels[selected_index]
        select_image_state.set_selected_image(selected_image)
        #print(f"Selected image: {selected_image[1]}")
        #return f"Selected: {selected_image[1]}"
    else:
        select_image_state.set_selected_image(None)
        return "No image selected"
        
        
        


import sys
import platform
import winreg


def get_windows_version():
    # 方法1：使用 platform 模块
    win_ver = platform.win32_ver()[0]

    # 方法2：通过注册表
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
        version = winreg.QueryValueEx(key, "CurrentBuildNumber")[0]

        # Windows 10 和 11 的判断
        if int(version) >= 22000:
            return "Windows 11"
        else:
            return "Windows 10"
    except:
        return f"Windows {win_ver}"


# 使用示例
#print(get_windows_version())


from typing import Iterable

def get_progress_bar(iterable: Iterable, description: str, total_num: int) -> Iterable:
    """
    根据 Windows 版本返回相应的进度条
    
    Args:
        iterable: 要迭代的对象
        description: 进度条描述
    
    Returns:
        进度条包装的迭代器
    """
    _ = get_windows_version()
    # if "Windows 11" in windows_version:
    #     from rich.progress import track
    #     return track(iterable, description=description, total=total_num)
    # else:
    from tqdm import tqdm
    return tqdm(
        iterable,
        desc=description or "处理中",
        total=total_num,
        dynamic_ncols=True,
        leave=True,
        file=sys.stdout,
        mininterval=1.0,
    )
