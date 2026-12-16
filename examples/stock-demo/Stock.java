/** 库存响应，字段与接口样本保持一致。 */
public class Stock {
    public long id;
    public int quantity;

    /** 验证 Java 源码能被编译并运行。 */
    public static void main(String[] args) {
        Stock stock = new Stock();
        stock.id = 1L;
        stock.quantity = 8;
        System.out.println(stock.id + " " + stock.quantity);
    }
}
