################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/file.py
# @Description: Local file transport: reads a UTF-8 text file addressed by the
#               dataset locator, so files take the same pipeline as the wire.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from pathlib import Path

# Local Modules
from datainfra.contract.errors import SpecError, TransportError
from datainfra.contract.ports import (
    TransportCapabilities,
    TransportRequest,
    TransportResponse,
)

################################################################################
# Module Constants
################################################################################
# 默认编码：CSV 与 JSON 绝大多数是 UTF-8，带 BOM 的由调用方显式声明
DEFAULT_ENCODING: str = "utf-8"


################################################################################
# Module Classes
################################################################################
class FileTransport:
    """
    Read a text file from disk as if it were a remote response.

    Exists so a CSV or JSON dump takes the same pipeline as an API: same
    decoder, same policies, same provenance. Plain text has no write semantics
    to define, so this transport only reads; a format that does define them
    (see :class:`~datainfra.transport.csv.CsvTransport`) adds writing on top.

    :param root: Directory the locators are resolved against.
    :param encoding: Text encoding used to read files.
    :raises SpecError: If ``root`` is not a directory.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    # 只读本地文件，没有共享状态，因此可以并发共用
    capabilities = TransportCapabilities()

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self, root: str | Path = ".", *, encoding: str = DEFAULT_ENCODING
    ) -> None:
        """
        Resolve the root directory once.

        :param root: Directory the locators are resolved against.
        :param encoding: Text encoding used to read files.
        :raises SpecError: If ``root`` is not a directory.
        """
        # 根目录必须存在：拼错路径时应该在构造期报错，而不是第一次取数才炸
        resolved = Path(root).expanduser().resolve()
        if not resolved.is_dir():
            raise SpecError(f"file root is not a directory: {root!r}")

        # 保存解析后的绝对路径，后续每个 locator 都要与它比对
        self._root = resolved
        self._encoding = encoding

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Read the file the locator points at.

        :param request: Request whose ``locator`` is a path relative to root.
        :return: Response carrying the file text.
        :raises TransportError: If the file is missing, outside the root, or not
            decodable.
        """
        # 定位串缺省用数据集名，避免静默读到根目录
        relative = request.locator or request.dataset
        path = self._resolve(relative, request.dataset)

        try:
            text = path.read_text(encoding=self._encoding)
        except FileNotFoundError as error:
            message = f"file not found for {request.dataset!r}: {relative!r}"
            raise TransportError(
                message, dataset=request.dataset, retryable=False
            ) from error
        except (OSError, UnicodeDecodeError) as error:
            message = f"cannot read {relative!r}: {error}"
            raise TransportError(
                message, dataset=request.dataset, retryable=False
            ) from error

        return TransportResponse(payload=text)

    def close(self) -> None:
        """
        Release nothing: every call opens and closes its own file handle.
        """
        # 端口要求幂等关闭，无状态传输无事可做
        return

    ############################################################################
    # Helper Methods
    ############################################################################
    def _resolve(self, relative: str, dataset: str) -> Path:
        """
        Resolve a locator, refusing anything outside the root.

        :param relative: Locator as written in the dataset declaration.
        :param dataset: Dataset name, used in the error message.
        :return: Absolute path inside the root.
        :raises TransportError: If the path escapes the root.
        """
        # `..` 与绝对路径都能逃出根目录，读取范围必须钉死在 root 之内
        candidate = (self._root / relative).resolve()
        if not candidate.is_relative_to(self._root):
            message = f"locator {relative!r} of {dataset!r} escapes the root"
            raise TransportError(message, dataset=dataset, retryable=False)
        return candidate
