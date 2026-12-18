import com.sun.source.tree.*;
import com.sun.source.util.*;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import javax.lang.model.element.Modifier;
import javax.tools.*;

/** 从声明和静态常量中提取映射，动态表达式逐项记录。 */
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

    private record Scope(CompilationUnitTree unit, String owner) {}
    private record Constant(Scope scope, ExpressionTree value) {}
    private static final Map<String, List<Constant>> constants = new HashMap<>();
    private static final Map<String, String> resolved = new HashMap<>();

    private static String pkg(CompilationUnitTree unit) {
        return unit.getPackageName() == null ? "" : unit.getPackageName() + ".";
    }

    /** 先收集全部选定模块的静态常量，再按声明所在文件解析引用。 */
    private static void collect(CompilationUnitTree unit, ClassTree type, String owner) {
        Scope scope = new Scope(unit, owner);
        for (Tree member : type.getMembers()) {
            if (member instanceof ClassTree nested) {
                collect(unit, nested, owner + "." + nested.getSimpleName());
            }
            if (!(member instanceof VariableTree field)) continue;
            Set<Modifier> flags = field.getModifiers().getFlags();
            if (type.getKind() != Tree.Kind.INTERFACE &&
                    !(flags.contains(Modifier.STATIC) && flags.contains(Modifier.FINAL))) continue;
            constants.computeIfAbsent(owner + "." + field.getName(), k -> new ArrayList<>())
                    .add(new Constant(scope, field.getInitializer()));
        }
    }

    private static String target(Scope scope, String name) {
        String local = scope.owner() + "." + name;
        if (constants.containsKey(local)) return local;
        if (constants.containsKey(name)) return name;
        String first = name.split("[.]", 2)[0];
        Set<String> explicit = new HashSet<>();
        Set<String> wild = new HashSet<>();
        for (ImportTree item : scope.unit().getImports()) {
            String path = item.getQualifiedIdentifier().toString();
            if (path.endsWith("." + first)) explicit.add(path + name.substring(first.length()));
            if (path.endsWith(".*")) wild.add(path.substring(0, path.length() - 1) + name);
        }
        if (explicit.size() == 1) return explicit.iterator().next();
        if (!explicit.isEmpty()) return "";
        String sibling = pkg(scope.unit()) + name;
        if (constants.containsKey(sibling)) return sibling;
        wild.retainAll(constants.keySet());
        return wild.size() == 1 ? wild.iterator().next() : "";
    }

    private static String resolve(Scope scope, ExpressionTree expression, Set<String> visiting, int depth) {
        if (depth > 48 || expression == null) throw new IllegalArgumentException();
        if (expression instanceof LiteralTree literal && literal.getValue() != null)
            return literal.getValue().toString();
        if (expression instanceof ParenthesizedTree group)
            return resolve(scope, group.getExpression(), visiting, depth + 1);
        if (expression instanceof BinaryTree bin && bin.getKind() == Tree.Kind.PLUS) {
            String left = resolve(scope, bin.getLeftOperand(), visiting, depth + 1);
            String right = resolve(scope, bin.getRightOperand(), visiting, depth + 1);
            if (left.length() + right.length() > 4096) throw new IllegalArgumentException();
            return left + right;
        }
        if (expression instanceof IdentifierTree || expression instanceof MemberSelectTree) {
            String key = target(scope, expression.toString());
            if (resolved.containsKey(key)) return resolved.get(key);
            List<Constant> entries = constants.get(key);
            if (entries != null && entries.size() == 1 && visiting.add(key)) {
                var entry = entries.get(0);
                String result = resolve(entry.scope(), entry.value(), visiting, depth + 1);
                visiting.remove(key);
                resolved.put(key, result);
                return result;
            }
        }
        throw new IllegalArgumentException();
    }

    private static List<String> values(Scope scope, AnnotationTree item, String fallback, String... names) {
        if (item != null) for (var arg : item.getArguments()) {
            String key = arg instanceof AssignmentTree a ? a.getVariable().toString() : "value";
            if (!List.of(names).contains(key)) continue;
            var expression = arg instanceof AssignmentTree a ? a.getExpression() : arg;
            var entries = expression instanceof NewArrayTree arr ? arr.getInitializers() : List.of(expression);
            Set<String> choices = new LinkedHashSet<>();
            for (var entry : entries) {
                if (key.equals("method") && entry.toString().matches("(?:.*[.])?[A-Z]+")) {
                    choices.add(simple(entry));
                } else {
                    try {
                        choices.add(resolve(scope, entry, new HashSet<>(), 0));
                    } catch (IllegalArgumentException dynamic) {
                        if (entries.size() == 1) throw dynamic;
                        // 标记未解析的数组成员，保留其余可确定的映射。
                        choices.add(null);
                    }
                }
            }
            if (!choices.isEmpty()) return new ArrayList<>(choices);
        }
        return Collections.singletonList(fallback);
    }

    private static String value(Scope scope, AnnotationTree item, String fallback, String... names) {
        var entries = values(scope, item, fallback, names);
        if (entries.size() != 1 || (entries.get(0) == null && fallback != null)) throw new IllegalArgumentException();
        return entries.get(0);
    }

    private static void emit(PrintWriter out, String... values) {
        for (String field : values) {
            if (field.chars().anyMatch(Character::isISOControl)) {
                throw new IllegalArgumentException("注解含控制字符");
            }
        }
        out.println(String.join("\t", values));
    }

    /** 仅提取 Bean 直接返回的路由，组合条件由调用方保留复核。 */
    private static void functionalRoute(Scope scope, MethodTree method, PrintWriter out, String file, String line) {
        if (method.getBody() == null || !method.getReturnType().toString().matches("(?:[\\w.]+\\.)?RouterFunction(?:<.*>)?")) return;
        var statements = method.getBody().getStatements();
        if (statements.size() != 1 || !(statements.get(0) instanceof ReturnTree returned)
                || !(returned.getExpression() instanceof MethodInvocationTree route)
                || !route.getMethodSelect().toString().equals("RouterFunctions.route")
                || route.getArguments().size() != 2) return;
        ExpressionTree predicate = route.getArguments().get(0);
        if (predicate instanceof MethodInvocationTree call &&
                call.getMethodSelect() instanceof MemberSelectTree member && member.getIdentifier().contentEquals("and")) {
            predicate = member.getExpression();
        }
        if (!(predicate instanceof MethodInvocationTree verb) ||
                !verb.getMethodSelect().toString().matches("RequestPredicates[.](GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)") ||
                verb.getArguments().size() != 1) return;
        try {
            String path = resolve(scope, verb.getArguments().get(0), new HashSet<>(), 0);
            emit(out, file, line, "functional", simple(verb.getMethodSelect()), path);
        } catch (IllegalArgumentException dynamic) {
            emit(out, file, line, "unresolved", method.getName().toString());
        }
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
                if (annotation(mods, "Bean") != null && method.getReturnType() != null)
                    functionalRoute(new Scope(unit, qualified), method, out, file, line);
                if (!controller && feign == null) continue;
                var route = annotation(mods, VERBS.keySet().toArray(String[]::new));
                if (route == null) continue;
                try {
                    var scope = new Scope(unit, qualified);
                    var base = annotation(modifiers, "RequestMapping");
                    var bases = values(scope, base, "", "value","path");
                    var paths = values(scope, route, "", "value","path");
                    var verbs = values(scope, route, VERBS.get(simple(route.getAnnotationType())), "method");
                    var inherited = values(scope, base, "*", "method");
                    boolean partial = false;
                    for (var alternatives : List.of(bases, paths, verbs, inherited)) {
                        if (alternatives.contains(null)) {
                            alternatives.remove(null);
                            partial = true;
                        }
                    }
                    if (partial) emit(out, file, line, "unresolved", name);
                    if (verbs.equals(List.of("*"))) verbs = inherited;
                    String prefix = value(scope, feign, "", "path");
                    String service = value(scope, feign, "", "name", "value");
                    if ((long) bases.size() * paths.size() * verbs.size() > 4096) throw new IllegalArgumentException();
                    var params = new ArrayList<String>();
                    for (var parameter : method.getParameters()) {
                        var param = annotation(parameter.getModifiers(), "PathVariable", "RequestParam");
                        if (param == null) continue;
                        String key = value(scope, param, parameter.getName().toString(), "name","value");
                        String binding = simple(param.getAnnotationType());
                        if (binding.equals("RequestParam") && (value(scope, param, "true", "required").equals("false")
                                || value(scope, param, null, "defaultValue") != null)) binding = "OptionalParam";
                        params.add(binding + ":" + key + ":" + parameter.getType());
                    }
                    boolean guarded = annotation(mods, "RequiresPermissions", "InnerAuth") != null
                            || annotation(modifiers, "RequiresPermissions", "InnerAuth") != null;
                    for (String parent : bases) for (String suffix : paths) for (String verb : verbs) {
                        String path = "/" + prefix + (parent.isEmpty() ? "" : "/" + parent)
                                + (suffix.isEmpty() ? "" : "/" + suffix);
                        emit(out, file, line, feign == null ? "endpoint" : "client", service,
                                verb, path, String.join(";", params), Boolean.toString(guarded));
                    }
                } catch (IllegalArgumentException unresolved) {
                    emit(out, file, line, "unresolved", name);
                }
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
            var units = new ArrayList<CompilationUnitTree>();
            for (var unit : task.parse()) {
                units.add(unit);
                for (var node : unit.getTypeDecls())
                    if (node instanceof ClassTree type) collect(unit, type, pkg(unit) + type.getSimpleName());
            }
            for (var unit : units) {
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
