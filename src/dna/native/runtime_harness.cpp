#include "runtime_harness.h"

#include <QAbstractButton>
#include <QApplication>
#include <QComboBox>
#include <QCoreApplication>
#include <QElapsedTimer>
#include <QFile>
#include <QHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonValue>
#include <QMap>
#include <QSet>
#include <QLabel>
#include <QLineEdit>
#include <QPlainTextEdit>
#include <QTableWidget>
#include <QTextEdit>
#include <QTest>
#include <QThread>
#include <QVariant>
#include <memory>

namespace {
QJsonArray planTests;
QSet<QString> passedTests;
QString planError;

const QHash<QString, QString> &actionRegistry() {
    static const QHash<QString, QString> registry = {
        {"click", "button_click"}, {"double_click", "button_double_click"},
        {"set_text", "text_set"}, {"clear", "text_clear"},
        {"key_press", "key_press"}, {"check", "check_state"},
        {"uncheck", "check_state"}, {"select", "combo_select"},
        {"read_text", "property_read"}, {"read_property", "property_read"},
        {"read_value", "property_read"}, {"is_visible", "property_read"},
        {"is_enabled", "property_read"}, {"table_cell", "table_cell"},
        {"wait_for", "wait_for_state"}
    };
    return registry;
}

bool loadPlan() {
    if (!planTests.isEmpty() || !planError.isEmpty()) return planError.isEmpty();
    QFile file(qEnvironmentVariable("DNA_PLAN_PATH"));
    if (!file.open(QIODevice::ReadOnly)) {
        planError = QStringLiteral("Cannot open runtime Test IR plan");
        return false;
    }
    QJsonParseError parseError;
    const auto document = QJsonDocument::fromJson(file.readAll(), &parseError);
    if (parseError.error != QJsonParseError::NoError || !document.isObject()) {
        planError = QStringLiteral("Runtime Test IR JSON is invalid");
        return false;
    }
    planTests = document.object().value("tests").toArray();
    if (planTests.isEmpty()) {
        planError = QStringLiteral("Runtime Test IR contains no tests");
        return false;
    }
    return true;
}

QJsonObject scenarioFor(const QString &id) {
    for (const auto &value : planTests) {
        const auto scenario = value.toObject();
        if (scenario.value("test_id").toString() == id) return scenario;
    }
    return {};
}

QWidget *resolve(QWidget *window, const QJsonObject &selector, QString *error) {
    const auto name = selector.value("object_name").toString();
    if (name.isEmpty()) {
        *error = QStringLiteral("Runtime widget selectors require object_name");
        return nullptr;
    }
    const auto matches = window->findChildren<QWidget *>(name);
    if (matches.size() != 1) {
        *error = QStringLiteral("Widget selector is missing or ambiguous: ") + name;
        return nullptr;
    }
    auto *widget = matches.constFirst();
    const auto expectedType = selector.value("widget_type").toString();
    if (!expectedType.isEmpty() && !widget->inherits(expectedType.toUtf8().constData())) {
        *error = QStringLiteral("Widget class did not match selector: ") + name;
        return nullptr;
    }
    return widget;
}

QVariant property(QWidget *widget, const QString &name) {
    if (name == "text") {
        if (auto *edit = qobject_cast<QLineEdit *>(widget)) return edit->text();
        if (auto *edit = qobject_cast<QTextEdit *>(widget)) return edit->toPlainText();
        if (auto *edit = qobject_cast<QPlainTextEdit *>(widget)) return edit->toPlainText();
        if (auto *label = qobject_cast<QLabel *>(widget)) return label->text();
        if (auto *button = qobject_cast<QAbstractButton *>(widget)) return button->text();
        if (auto *combo = qobject_cast<QComboBox *>(widget)) return combo->currentText();
    }
    if (name == "value") return widget->property("value");
    if (name == "visible") return widget->isVisible();
    if (name == "enabled") return widget->isEnabled();
    return {};
}

bool runAction(const QJsonObject &step, QWidget *window, QString *error) {
    const auto declaredAction = step.value("action").toString();
    const auto handler = actionRegistry().constFind(declaredAction);
    if (handler == actionRegistry().cend()) {
        *error = QStringLiteral("Unsupported runtime action: ") + declaredAction;
        return false;
    }
    const auto action = handler.value();
    const auto selector = step.value("target").toObject();
    QWidget *widget = resolve(window, selector, error);
    if (!widget) return false;
    const auto value = step.value("value");
    const auto parameters = step.value("parameters").toObject();
    if (action == "wait_for_state") {
        const auto state = parameters.value("state").toString("visible");
        QElapsedTimer timer;
        timer.start();
        while (timer.elapsed() < int(step.value("timeout_seconds").toDouble(5) * 1000)) {
            const bool ready = state == "enabled" ? widget->isEnabled() : widget->isVisible();
            if (ready) return true;
            QCoreApplication::processEvents();
            QThread::msleep(10);
        }
        *error = QStringLiteral("Timed out waiting for widget state: ") + state;
        return false;
    }
    if (action == "button_click" || action == "button_double_click") {
        auto *button = qobject_cast<QAbstractButton *>(widget);
        if (!button) { *error = QStringLiteral("Click requires an abstract button"); return false; }
        if (action == "button_click") QTest::mouseClick(button, Qt::LeftButton);
        else QTest::mouseDClick(button, Qt::LeftButton);
        return true;
    }
    if (action == "text_set" || action == "text_clear") {
        if (auto *edit = qobject_cast<QLineEdit *>(widget)) {
            if (action == "text_clear") edit->clear(); else edit->setText(value.toString());
            return true;
        }
        if (auto *edit = qobject_cast<QTextEdit *>(widget)) {
            if (action == "text_clear") edit->clear(); else edit->setPlainText(value.toString());
            return true;
        }
        *error = QStringLiteral("Text action requires QLineEdit or QTextEdit");
        return false;
    }
    if (action == "check_state") {
        auto *button = qobject_cast<QAbstractButton *>(widget);
        if (!button || !button->isCheckable()) {
            *error = QStringLiteral("Check action requires a checkable button"); return false;
        }
        button->setChecked(declaredAction == "check");
        return true;
    }
    if (action == "combo_select") {
        auto *combo = qobject_cast<QComboBox *>(widget);
        if (!combo) { *error = QStringLiteral("Select action requires QComboBox"); return false; }
        const int index = combo->findText(value.toString());
        if (index < 0) { *error = QStringLiteral("Dropdown item was not found"); return false; }
        combo->setCurrentIndex(index);
        return true;
    }
    if (action == "key_press") {
        static const QMap<QString, int> keys = {
            {"Return", Qt::Key_Return}, {"Enter", Qt::Key_Enter}, {"Tab", Qt::Key_Tab},
            {"Backspace", Qt::Key_Backspace}, {"Delete", Qt::Key_Delete},
            {"Escape", Qt::Key_Escape}, {"Space", Qt::Key_Space},
            {"Left", Qt::Key_Left}, {"Right", Qt::Key_Right}, {"Up", Qt::Key_Up},
            {"Down", Qt::Key_Down}
        };
        const auto keyName = value.toString();
        int key = keys.value(keyName, 0);
        if (!key && keyName.size() == 1 && keyName.at(0).isLetter()) key = keyName.at(0).toUpper().unicode();
        if (!key) { *error = QStringLiteral("Key is not in the supported allowlist"); return false; }
        QTest::keyClick(widget, static_cast<Qt::Key>(key));
        return true;
    }
    if (action == "table_cell") {
        auto *table = qobject_cast<QTableWidget *>(widget);
        const int row = parameters.value("row").toInt(-1);
        const int column = parameters.value("column").toInt(-1);
        if (!table || row < 0 || column < 0 || !table->item(row, column)) {
            *error = QStringLiteral("Table cell is unavailable"); return false;
        }
        qInfo().noquote() << "DNA_OBSERVATION" << step.value("action_id").toString()
                          << table->item(row, column)->text();
        return true;
    }
    if (action == "property_read") {
        QString name = parameters.value("property").toString("text");
        if (declaredAction == "read_value") name = "value";
        if (declaredAction == "is_visible") name = "visible";
        if (declaredAction == "is_enabled") name = "enabled";
        const auto observed = property(widget, name);
        if (!observed.isValid()) { *error = QStringLiteral("Observation property is unavailable"); return false; }
        qInfo().noquote() << "DNA_OBSERVATION" << step.value("action_id").toString()
                          << observed.toString();
        return true;
    }
    *error = QStringLiteral("Runtime action handler is unavailable: ") + action;
    return false;
}

bool assertScenario(const QJsonObject &spec, QWidget *window, QString *actualText, QString *error) {
    const auto selector = spec.value("target").toObject();
    const auto name = selector.value("object_name").toString();
    const auto propertyName = spec.value("property").toString();
    QWidget *widget = nullptr;
    QVariant actual;
    if (propertyName == "exists") {
        const auto matches = window->findChildren<QWidget *>(name);
        actual = matches.size() == 1;
        if (matches.size() > 1) { *error = QStringLiteral("Existence selector is ambiguous"); return false; }
    } else {
        widget = resolve(window, selector, error);
        if (!widget) return false;
        actual = property(widget, propertyName);
        if (!actual.isValid()) { *error = QStringLiteral("Assertion observation is unavailable"); return false; }
    }
    *actualText = actual.toString();
    const auto expected = spec.value("expected");
    const auto op = spec.value("operator").toString();
    bool passed = false;
    if (op == "equals") {
        if (spec.contains("tolerance") && actual.canConvert<double>() && expected.isDouble())
            passed = qAbs(actual.toDouble() - expected.toDouble()) <= spec.value("tolerance").toDouble();
        else passed = QJsonValue::fromVariant(actual) == expected;
    } else if (op == "not_equals") passed = QJsonValue::fromVariant(actual) != expected;
    else if (op == "true") passed = actual.toBool();
    else if (op == "false") passed = !actual.toBool();
    else if (op == "contains") passed = actual.toString().contains(expected.toString());
    else if (op == "greater_than" && expected.isDouble()) passed = actual.toDouble() > expected.toDouble();
    else if (op == "less_than" && expected.isDouble()) passed = actual.toDouble() < expected.toDouble();
    else if (op == "range" && expected.isArray() && expected.toArray().size() == 2) {
        const auto bounds = expected.toArray();
        passed = actual.toDouble() >= bounds[0].toDouble() && actual.toDouble() <= bounds[1].toDouble();
    }
    if (!passed) *error = QStringLiteral("Assertion did not match the observed value");
    return passed;
}
}

class DnaRuntimeHarness : public QObject {
    Q_OBJECT
private slots:
    void executeScenario_data() {
        QTest::addColumn<QString>("testId");
        if (!loadPlan()) { QTest::newRow("_plan_error") << QStringLiteral("_plan_error"); return; }
        for (const auto &value : planTests) {
            const auto id = value.toObject().value("test_id").toString();
            QTest::newRow(id.toUtf8().constData()) << id;
        }
    }
    void executeScenario() {
        QFETCH(QString, testId);
        if (!loadPlan()) { QFAIL(qPrintable(planError)); return; }
        const auto scenario = scenarioFor(testId);
        if (scenario.isEmpty()) { QFAIL("Scenario was not present in Test IR"); return; }
        for (const auto &value : scenario.value("depends_on").toArray()) {
            const auto dependency = value.toString();
            if (!passedTests.contains(dependency)) {
                QSKIP(qPrintable(QStringLiteral("DNA_DEPENDENCY_BLOCKED:") + testId));
            }
        }
        std::unique_ptr<QWidget> window(dnaCreateApplication());
        if (!window) { QFAIL("Application profile factory returned null"); return; }
        window->show();
        if (!QTest::qWaitForWindowExposed(window.get(), 5000)) QSKIP("Interactive desktop unavailable");
        QString error;
        const auto cleanup = [&]() {
            for (const auto &step : scenario.value("cleanup").toArray()) {
                if (!runAction(step.toObject(), window.get(), &error))
                    QTest::qFail(qPrintable(QStringLiteral("Cleanup: ") + error), __FILE__, __LINE__);
            }
        };
        for (const auto &step : scenario.value("steps").toArray()) {
            if (!runAction(step.toObject(), window.get(), &error)) {
                cleanup();
                QTest::qFail(qPrintable(error), __FILE__, __LINE__);
                passedTests.remove(testId);
                return;
            }
        }
        const auto assertions = scenario.value("assertions").toArray();
        QString actual;
        if (assertions.isEmpty()) {
            cleanup();
            QTest::qFail("Scenario did not provide a required assertion", __FILE__, __LINE__);
            passedTests.remove(testId);
            return;
        }
        bool allAssertionsPassed = true;
        for (const auto &assertionValue : assertions) {
            const auto assertion = assertionValue.toObject();
            QString assertionActual;
            QString assertionError;
            const bool assertionPassed = assertScenario(
                assertion, window.get(), &assertionActual, &assertionError);
            if (actual.isNull()) actual = assertionActual;
            qInfo().noquote() << "DNA_ASSERTION_OBSERVATION" << testId
                              << assertion.value("assertion_id").toString() << assertionActual;
            if (!assertionPassed) {
                allAssertionsPassed = false;
                QTest::qFail(qPrintable(assertion.value("assertion_id").toString()
                                        + QStringLiteral(": ") + assertionError), __FILE__, __LINE__);
            }
        }
        if (!allAssertionsPassed) {
            cleanup();
            passedTests.remove(testId);
            return;
        }
        qInfo().noquote() << "DNA_OBSERVATION" << testId << actual;
        cleanup();
        QVERIFY2(true, "Runtime assertion passed");
        passedTests.insert(testId);
    }
};

QTEST_MAIN(DnaRuntimeHarness)
#include "runtime_harness.moc"
