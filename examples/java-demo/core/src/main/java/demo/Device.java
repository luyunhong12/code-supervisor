package demo;

/** 设备标识。 */
public final class Device {
    private final long id;

    /** 创建指定编号的设备。
     * @param id 设备编号
     */
    public Device(long id) {
        this.id = id;
    }

    /** 返回设备编号。
     * @return 设备编号
     */
    public long getId() {
        return id;
    }
}
