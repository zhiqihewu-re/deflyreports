"""Application processes perform I/O and Decimal calculations, not matrix algebra."""

import os

# Some openpyxl installations load NumPy even for plain export. Avoid creating
# a BLAS pool per API/worker process. An explicit deployment setting takes priority.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
