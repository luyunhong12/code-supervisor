import com.sun.source.tree.*;
import com.sun.source.util.*;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import javax.lang.model.element.Modifier;
import javax.tools.*;

/** 从声明中提取字面量映射。遇到无法确定的表达式时停止推断。 */
class SpringIndex {
    private static final Map<String, String> VERBS = Map.of(
        "GetMapping", "GET", "PutMapping", "PUT", "DeleteMapping", "DELETE",
        "PostMapping", "POST", "PatchMapping", "PATCH", "RequestMapping", "*");

    private static String simple(Tree name) {
        String text = name.toString();
        return text.substring(text.lastIndexOf('.') + 1);
    }

    private static AnnotationTree annotation(ModifiersTree modifiers, String... names) {
        for (var item : modifiers.getAnnotations()) {
            if (List.of(names).contains(simple(item.getAnnotationType()))) return item;
        }
        return null;
    }

    private static String value(AnnotationTree item, String fallback, String... names) {
        if (item == null) return fallback;
        for (var arg : item.getArguments()) {
            String key = arg instanceof AssignmentTree a ? a.getVariable().toString() : "value";
            if (!List.of(names).contains(key)) continue;
            var expression = arg instanceof AssignmentTree a ? a.getExpression() : arg;
            if (expression instanceof NewArrayTree arr && arr.getInitializers().size() == 1) {
                expression = arr.getInitializers().get(0);
            }
            if (key.equals("method") && expression.toString().matches("(RequestMethod\\.)?[A-Z]+")) {
                return simple(expression);
            }
            if (expression instanceof LiteralTree literal) {
                String text = literal.getValue().toString();
                if (!text.contains("${") && !text.contains("#{")) return text;
            }
            throw new IllegalArgumentException("动态注解或多值映射需要人工确认 " + item);
        }
        return fallback;
    }

    private static void emit(PrintWriter out, String... values) {
        for (String field : values) {
            if (field.chars().anyMatch(Character::isISOControl)) {
                throw new IllegalArgumentException("注解含控制字符");
            }
        }
        out.println(String.join("\t", values));
    }

    private static void index(CompilationUnitTree unit, SourcePositions pos, PrintWriter out) {
        String file = Path.of(unit.getSourceFile().toUri()).toString();
        for (var node : unit.getTypeDecls()) {
            if (!(node instanceof ClassTree type)) continue;
            var modifiers = type.getModifiers();
            var feign = annotation(modifiers, "FeignClient");
            boolean controller = annotation(modifiers, "RestController", "Controller") != null;
            boolean mapper = type.getKind() == Tree.Kind.INTERFACE &&
                    (annotation(modifiers, "Mapper") != null || type.getSimpleName().toString().endsWith("Mapper"));
            String qualified = (unit.getPackageName() == null ? "" : unit.getPackageName() + ".") + type.getSimpleName();
            for (var member : type.getMembers()) {
                if (!(member instanceof MethodTree method)) continue;
                var mods = method.getModifiers();
                String line = Long.toString(unit.getLineMap().getLineNumber(pos.getStartPosition(unit, member)));
                String name = method.getName().toString();
                if (annotation(mods, "Transactional") != null &&
                        (!mods.getFlags().contains(Modifier.PUBLIC) && type.getKind() != Tree.Kind.INTERFACE
                         || mods.getFlags().contains(Modifier.STATIC))) {
                    emit(out, file, line, "transaction", name);
                }
                if (mapper && method.getBody() == null && annotation(mods, "Select","Insert","Update","Delete",
                        "SelectProvider","InsertProvider","UpdateProvider","DeleteProvider") == null) {
                    emit(out, file, line, "mapper", qualified, name);
                }
                if (!controller && feign == null) continue;
                var route = annotation(mods, VERBS.keySet().toArray(String[]::new));
                if (route == null) continue;
                var base = annotation(modifiers, "RequestMapping");
                String path = ("/" + value(feign, "", "path") + "/" + value(base, "", "value","path")
                        + "/" + value(route, "", "value","path")).replaceAll("/+", "/");
                String verb = value(route, VERBS.get(simple(route.getAnnotationType())), "method");
                String service = value(feign, "", "name", "value");
                var params = new ArrayList<String>();
                for (var parameter : method.getParameters()) {
                    var param = annotation(parameter.getModifiers(), "PathVariable", "RequestParam");
                    if (param == null) continue;
                    String key = value(param, parameter.getName().toString(), "name","value");
                    String binding = simple(param.getAnnotationType());
                    if (binding.equals("RequestParam") && (value(param, "true", "required").equals("false")
                            || value(param, null, "defaultValue") != null)) binding = "OptionalParam";
                    params.add(binding + ":" + key + ":" + parameter.getType());
                }
                boolean guarded = annotation(mods, "RequiresPermissions", "InnerAuth") != null
                        || annotation(modifiers, "RequiresPermissions", "InnerAuth") != null;
                emit(out, file, line, feign == null ? "endpoint" : "client", service,
                        verb, path, String.join(";", params), Boolean.toString(guarded));
            }
        }
        emit(out, file, "1", "done");
    }

    private static void fields(CompilationUnitTree unit, PrintWriter out) {
        for (var node : unit.getTypeDecls()) {
            if (!(node instanceof ClassTree type)) continue;
            if (type.getKind() != Tree.Kind.CLASS || type.getExtendsClause() != null
                    || !unit.getSourceFile().getName().endsWith("/" + type.getSimpleName() + ".java")) {
                throw new IllegalArgumentException("仅支持单一无继承 DTO 类");
            }
            for (var member : type.getMembers()) {
                if (!(member instanceof VariableTree field)) continue;
                var flags = field.getModifiers().getFlags();
                if (flags.contains(Modifier.STATIC) || flags.contains(Modifier.TRANSIENT)) continue;
                if (annotation(field.getModifiers(), "JsonIgnore","JsonProperty","JsonAlias","JsonUnwrapped") != null) {
                    throw new IllegalArgumentException("自定义序列化字段需要人工核实");
                }
                emit(out, field.getName().toString(), field.getType().toString());
            }
        }
    }

    public static void main(String[] args) throws Exception {
        var compiler = ToolProvider.getSystemJavaCompiler();
        var paths = Files.readAllLines(Path.of(args[0])).stream().map(Path::of).toList();
        var diagnostics = new DiagnosticCollector<JavaFileObject>();
        try (var manager = compiler.getStandardFileManager(diagnostics, Locale.ROOT, StandardCharsets.UTF_8);
             var report = new PrintWriter(args[1], StandardCharsets.UTF_8)) {
            var task = (JavacTask) compiler.getTask(null, manager, diagnostics,
                    List.of("-proc:none", "--release", args[2]), null, manager.getJavaFileObjectsFromPaths(paths));
            var positions = Trees.instance(task).getSourcePositions();
            for (var unit : task.parse()) {
                if (args.length == 4 && args[3].equals("dto")) fields(unit, report);
                else index(unit, positions, report);
            }
            for (var item : diagnostics.getDiagnostics()) {
                if (item.getKind() == Diagnostic.Kind.ERROR) throw new IllegalArgumentException(item.toString());
            }
            if (report.checkError()) throw new java.io.IOException("Cannot write Spring index");
        }
    }
}
