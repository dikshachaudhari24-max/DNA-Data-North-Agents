#pragma once

#include <QMainWindow>

QT_BEGIN_NAMESPACE
namespace Ui { class CalculatorWindow; }
QT_END_NAMESPACE

class CalculatorWindow : public QMainWindow
{
    Q_OBJECT
public:
    explicit CalculatorWindow(QWidget *parent = nullptr);
    ~CalculatorWindow() override;
private slots:
    void addValues();
    void subtractValues();
private:
    Ui::CalculatorWindow *ui;
};
