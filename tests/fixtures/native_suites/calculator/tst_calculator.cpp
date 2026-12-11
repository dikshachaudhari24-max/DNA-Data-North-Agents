#include <QtTest>
#include <QLineEdit>
#include <QPushButton>
#include <QLabel>
#include "calculatorwindow.h"

class TestCalculator : public QObject
{
    Q_OBJECT
private slots:
    void testAddition();
    void testSubtraction();
    void testInvalidInput();
};

void TestCalculator::testAddition()
{
    CalculatorWindow window;
    window.show();
    if (!QTest::qWaitForWindowExposed(&window, 5000)) QSKIP("Interactive desktop unavailable");
    QTest::mouseClick(window.findChild<QPushButton *>("addButton"), Qt::LeftButton);
    const auto actual = window.findChild<QLabel *>("outputLabel")->text();
    qInfo().noquote() << "DNA_OBSERVATION CALC001" << actual;
    QCOMPARE(actual, QStringLiteral("30"));
}

void TestCalculator::testSubtraction()
{
    CalculatorWindow window;
    window.show();
    if (!QTest::qWaitForWindowExposed(&window, 5000)) QSKIP("Interactive desktop unavailable");
    QTest::mouseClick(window.findChild<QPushButton *>("subtractButton"), Qt::LeftButton);
    const auto actual = window.findChild<QLabel *>("outputLabel")->text();
    qInfo().noquote() << "DNA_OBSERVATION CALC002" << actual;
    QCOMPARE(actual, QStringLiteral("-10"));
}

void TestCalculator::testInvalidInput()
{
    CalculatorWindow window;
    window.show();
    if (!QTest::qWaitForWindowExposed(&window, 5000)) QSKIP("Interactive desktop unavailable");
    window.findChild<QLineEdit *>("firstInput")->setText("abc");
    QTest::mouseClick(window.findChild<QPushButton *>("addButton"), Qt::LeftButton);
    const auto actual = window.findChild<QLabel *>("outputLabel")->text();
    qInfo().noquote() << "DNA_OBSERVATION CALC003" << actual;
    QCOMPARE(actual, QStringLiteral("Invalid input"));
}

QTEST_MAIN(TestCalculator)
#include "tst_calculator.moc"
