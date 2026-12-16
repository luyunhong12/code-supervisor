package demo;

@RestController
@RequestMapping("/device")
class DeviceController {
    @RequiresPermissions("device:read")
    @GetMapping("/{id}")
    public String read(@PathVariable("id") Long id) {
        return id.toString();
    }
}
