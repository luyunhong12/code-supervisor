"""生成两帧无硬件遥测数据。"""

import json

print(
    json.dumps(
        [
            {"deviceId": "demo", "sequence": i, "position": i * 0.25, "fault": i == 2}
            for i in (1, 2)
        ]
    )
)
