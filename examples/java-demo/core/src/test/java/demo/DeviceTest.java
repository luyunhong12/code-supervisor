package demo;

import org.junit.Test;
import static org.junit.Assert.assertEquals;

/** 设备标识测试。 */
public class DeviceTest {
    /** 编号应保留长整型精度。 */
    @Test
    public void preservesId() {
        assertEquals(4294967296L, new Device(4294967296L).getId());
    }
}
