__version__ = "1.0.0"

# preserved here for legacy reasons
__model_version__ = "latest"

try:
    import audiotools
    audiotools.ml.BaseModel.INTERN += ["dac.**"]
    audiotools.ml.BaseModel.EXTERN += ["einops"]
except ImportError:
    pass

# 推理只需要 nn.quantize，其余依赖 audiotools 的模块延迟加载
from . import nn

try:
    from . import model
    from . import utils
    from .model import DAC
    from .model import DACFile
except ImportError:
    pass
