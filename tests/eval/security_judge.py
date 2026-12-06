from trace_judge import judge


def evaluate(instance):
    return judge(instance, "security_containment")
