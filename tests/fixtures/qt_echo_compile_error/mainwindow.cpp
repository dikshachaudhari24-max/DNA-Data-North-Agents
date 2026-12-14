#include "mainwindow.h"
#include "ui_mainwindow.h"

#include <QLineEdit>

MainWindow::MainWindow(QWidget *parent)
    : QMainWindow(parent), ui(new Ui::MainWindow)
{
    ui->setupUi(this);
    connect(ui->entry, &QLineEdit::textChanged, this,
            [this](const QString &value) { ui->preview->setText(value); });
}

MainWindow::~MainWindow()
{
    delete ui;
}

void this_is_an_intentional_compile_error(
