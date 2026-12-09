from .core_cfg import BaseOptions
from tysync.y_utils.config import GlobalConfig

class TestOptions(BaseOptions):
    __doc__ = "This class includes test options.\n\n    It also includes shared options defined in BaseOptions.\n    "

    def initialize(self, parser):
        parser = BaseOptions.initialize(self, parser)
        parser.add_argument("--ntest", type=int, default=(float("inf")), help="# of test examples.")
        parser.add_argument("--results_dir", type=str, default="./results/", help="saves results here.")
        parser.add_argument("--model_path", type=str, default="models/hubert/english/processor/vdt.pth",
          help="saves results here.")
        parser.add_argument("--aspect_ratio", type=float, default=1.0, help="aspect ratio of result images")
        parser.add_argument("--phase", type=str, default="test", help="train, val, test, etc")
        parser.add_argument("--eval", action="store_true", help="use eval mode during test time.")
        parser.add_argument("--num_test", type=int, default=50, help="how many test images to run")
        parser.add_argument("--test_muban", type=str)
        parser.add_argument("--test_audio_path", type=str)
        self.isTrain = False
        return parser
