#include "calculatorwindow.h"
#include "ui_mainwindow.h"

CalculatorWindow::CalculatorWindow(QWidget *parent)
    : QMainWindow(parent), ui(new Ui::CalculatorWindow)
{
    ui->setupUi(this);
    connect(ui->addButton, &QPushButton::clicked, this, &CalculatorWindow::addValues);
    connect(ui->subtractButton, &QPushButton::clicked, this, &CalculatorWindow::subtractValues);
}

CalculatorWindow::~CalculatorWindow() { delete ui; }

void CalculatorWindow::addValues()
{
    bool firstOk = false, secondOk = false;
    const int first = ui->firstInput->text().toInt(&firstOk);
    const int second = ui->secondInput->text().toInt(&secondOk);
    ui->outputLabel->setText(firstOk && secondOk ? QString::number(first + second) : "Invalid input");
}

void CalculatorWindow::subtractValues()
{
    bool firstOk = false, secondOk = false;
    const int first = ui->firstInput->text().toInt(&firstOk);
    const int second = ui->secondInput->text().toInt(&secondOk);
    ui->outputLabel->setText(firstOk && secondOk ? QString::number(first - second) : "Invalid input");
}
