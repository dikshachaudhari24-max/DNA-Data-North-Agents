#include "mainwindow.h"
#include "ui_mainwindow.h"

#include <QPushButton>

MainWindow::MainWindow(QWidget *parent)
    : QMainWindow(parent), ui(new Ui::MainWindow)
{
    ui->setupUi(this);
    connect(ui->pushButton, &QPushButton::clicked, this,
            [this] { ui->outputLabel->setText("10"); });
    connect(ui->pushButton_2, &QPushButton::clicked, this,
            [this] { ui->outputLabel->setText("20"); });
}

MainWindow::~MainWindow()
{
    delete ui;
}

void this_is_an_intentional_compile_error(
