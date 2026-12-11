#include <QtTest>
#include <QLabel>
#include <QPushButton>

#include "mainwindow.h"

class TestButtonApp : public QObject
{
    Q_OBJECT

private slots:
    void testButton1();
    void testButton2();
};

void TestButtonApp::testButton1()
{
    MainWindow window;
    window.show();
    if (!QTest::qWaitForWindowExposed(&window, 5000))
        QSKIP("Interactive desktop is unavailable; GUI test was not run");

    auto *button = window.findChild<QPushButton *>("pushButton");
    auto *label = window.findChild<QLabel *>("outputLabel");
    QVERIFY2(button != nullptr, "Button 1 widget 'pushButton' was not found");
    QVERIFY2(label != nullptr, "Output label widget 'outputLabel' was not found");

    QTest::mouseClick(button, Qt::LeftButton);
    qInfo().noquote() << "DNA_OBSERVATION TC001" << label->text();
    QCOMPARE(label->text(), QStringLiteral("10"));
}

void TestButtonApp::testButton2()
{
    MainWindow window;
    window.show();
    if (!QTest::qWaitForWindowExposed(&window, 5000))
        QSKIP("Interactive desktop is unavailable; GUI test was not run");

    auto *button = window.findChild<QPushButton *>("pushButton_2");
    auto *label = window.findChild<QLabel *>("outputLabel");
    QVERIFY2(button != nullptr, "Button 2 widget 'pushButton_2' was not found");
    QVERIFY2(label != nullptr, "Output label widget 'outputLabel' was not found");

    QTest::mouseClick(button, Qt::LeftButton);
    qInfo().noquote() << "DNA_OBSERVATION TC002" << label->text();
    QCOMPARE(label->text(), QStringLiteral("20"));
}

QTEST_MAIN(TestButtonApp)
#include "tst_buttonapp.moc"
