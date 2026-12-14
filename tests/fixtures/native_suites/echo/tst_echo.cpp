#include <QtTest>
#include <QLabel>
#include <QLineEdit>

#include "mainwindow.h"

class TestEcho : public QObject
{
    Q_OBJECT

private slots:
    void testInitial();
    void testEcho();
};

void TestEcho::testInitial()
{
    MainWindow window;
    window.show();
    if (!QTest::qWaitForWindowExposed(&window, 5000))
        QSKIP("Interactive desktop is unavailable; GUI test was not run");

    auto *label = window.findChild<QLabel *>("preview");
    QVERIFY2(label, "Preview not found");
    qInfo().noquote() << "DNA_OBSERVATION TC001" << label->text();
    QCOMPARE(label->text(), QStringLiteral("Ready"));
}

void TestEcho::testEcho()
{
    MainWindow window;
    window.show();
    if (!QTest::qWaitForWindowExposed(&window, 5000))
        QSKIP("Interactive desktop is unavailable; GUI test was not run");

    auto *label = window.findChild<QLabel *>("preview");
    QVERIFY2(label, "Preview not found");
    auto *field = window.findChild<QLineEdit *>("entry");
    QVERIFY2(field, "Text entry not found");
    QTest::keyClicks(field, "delta");
    qInfo().noquote() << "DNA_OBSERVATION TC002" << label->text();
    QCOMPARE(label->text(), QStringLiteral("delta"));
}

QTEST_MAIN(TestEcho)
#include "tst_echo.moc"
