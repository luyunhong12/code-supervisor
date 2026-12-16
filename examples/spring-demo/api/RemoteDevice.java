package demo;

@FeignClient(name = "ruoyi-device")
interface RemoteDevice {
    @GetMapping("/device/{id}")
    String read(@PathVariable("id") Long id);
}
